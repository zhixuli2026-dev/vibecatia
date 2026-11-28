import { execFileSync } from "node:child_process";
import { mkdtempSync, readFileSync, rmdirSync, rmSync, writeFileSync } from "node:fs";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { join } from "node:path";

const root = new URL("../../", import.meta.url);
const storageEnvironment = ["VIBECATIA_S3_ENDPOINT", "VIBECATIA_S3_ACCESS_KEY", "VIBECATIA_S3_SECRET_KEY", "VIBECATIA_S3_BUCKET"];
const bucketScript = `
import os, sys
from vibecatia.backup import _configuration
_, store = _configuration()
assert store.bucket.startswith('vibecatia-qa-') and store.bucket.endswith('-restore')
if sys.argv[1] == 'create':
    store.client.create_bucket(Bucket=store.bucket)
else:
    for page in store.client.get_paginator('list_objects_v2').paginate(Bucket=store.bucket):
        keys = [{'Key': item['Key']} for item in page.get('Contents', [])]
        if keys:
            store.client.delete_objects(Bucket=store.bucket, Delete={'Objects': keys})
    store.client.delete_bucket(Bucket=store.bucket)
`;
const redisScript = `
import os, re
from redis import Redis
q = os.environ['VIBECATIA_EXPORT_QUEUE']
assert re.fullmatch(r'vibecatia:qa:[a-f0-9]{12}-restore', q)
cache = Redis.from_url(os.environ['VIBECATIA_REDIS_URL'])
cache.delete(q, q + ':health-check')
for prefix in ('job', 'result', 'retry', 'in-progress'):
    keys = list(cache.scan_iter(match=f'arq:{prefix}:{q}:*'))
    if keys:
        cache.delete(*keys)
`;

function execute(program: string, args: string[], label: string, env = process.env) {
  try {
    return execFileSync(program, args, {
      cwd: root, env, encoding: "utf8", stdio: ["ignore", "pipe", "pipe"], windowsHide: true, timeout: 90_000,
    }).trim();
  } catch {
    throw new Error(label + " failed in the isolated release environment.");
  }
}

async function loopbackPort() {
  const server = createServer();
  await new Promise<void>((resolve, reject) => server.once("error", reject).listen(0, "127.0.0.1", resolve));
  const address = server.address();
  await new Promise<void>((resolve, reject) => server.close(error => error ? reject(error) : resolve()));
  if (!address || typeof address === "string") throw new Error("No loopback TCP port could be selected.");
  return address.port;
}

export function releaseFixtureConfigured() {
  return !!(process.env.VIBE_E2E_PG_CLIENT_DIR && process.env.VIBE_E2E_NGINX_IMAGE &&
    /^vibecatia-qa-[a-f0-9]{12}$/.test(process.env.VIBE_TEST_COMPOSE ?? ""));
}

export async function restoredRelease(check: (origin: string) => Promise<void>) {
  if (!releaseFixtureConfigured()) throw new Error("Set up a disposable Compose fixture with PostgreSQL clients and Nginx.");
  const env = { ...process.env };
  const fixture = env.VIBE_TEST_COMPOSE!;
  const suffix = fixture.slice(-12);
  const source = new URL(env.VIBECATIA_DATABASE_URL!);
  const database = "vibecatia_qa_" + suffix;
  const queue = "vibecatia:qa:" + suffix;
  const image = env.VIBECATIA_IMAGE!;
  const network = env.VIBECATIA_INFRA_NETWORK!;
  const sourcePort = execute("docker", ["compose", "--project-name", fixture, "--env-file", ".env.example", "port", "api", "8100"], "Confirm fixture port", env);
  if (source.pathname !== "/" + database || source.username !== database + "_app" ||
      env.VIBECATIA_S3_BUCKET !== fixture || env.VIBECATIA_EXPORT_QUEUE !== queue ||
      sourcePort !== new URL(env.VIBE_TEST_URL!).host || !image || !network) {
    throw new Error("The backup source must belong to the isolated acceptance deployment.");
  }
  const runningImage = execute("docker", ["inspect", "--format", "{{.Image}}", fixture + "-api-1"], "Read source image", env);
  const configuredImage = execute("docker", ["image", "inspect", "--format", "{{.Id}}", image], "Read configured image", env);
  if (runningImage !== configuredImage) throw new Error("The archive source and restore must use the same release image.");

  const target = fixture + "-restore";
  const archive = fixture + "-archive";
  const proxy = target + "-https";
  const targetDatabase = database + "_restore";
  source.pathname = "/" + targetDatabase;
  const restoredEnv = {
    ...env,
    VIBECATIA_DATABASE_URL: source.href,
    VIBECATIA_MIGRATION_DATABASE_URL: source.href,
    VIBECATIA_S3_BUCKET: target,
    VIBECATIA_EXPORT_QUEUE: queue + "-restore",
    VIBECATIA_HTTP_PORT: "0",
  };
  const docker = (args: string[], label: string, variables = env) => execute("docker", args, label, variables);
  const compose = (args: string[]) => docker(["compose", "--project-name", target, "--env-file", ".env.example", ...args], "Restored Compose control", restoredEnv);
  const sql = (statement: string) => docker(["exec", source.hostname, "sh", "-c",
    'exec psql -X -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d postgres -c "$1"', "restore-fixture", statement], "Prepare restore database");
  const credentials = ["VIBECATIA_DATABASE_URL", ...storageEnvironment].flatMap(name => ["-e", name]);
  const bucket = (operation: string) => docker(["run", "--rm", "--network", network,
    ...credentials, image, "python", "-c", bucketScript, operation], "Restore bucket " + operation, restoredEnv);
  const backup = (operation: string, variables: NodeJS.ProcessEnv) => docker(["run", "--rm", "--user", "0",
    "--network", operation === "verify" ? "none" : network,
    "--mount", `type=volume,source=${archive},target=/stage`,
    "--mount", `type=bind,source=${env.VIBE_E2E_PG_CLIENT_DIR},target=/qa-pg,readonly`,
    "-e", "PATH=/qa-pg/bin:/app/.venv/bin:/usr/local/bin:/usr/bin:/bin", "-e", "LD_LIBRARY_PATH=/qa-pg/lib",
    ...credentials, image, "python", "-m", "vibecatia.backup", operation, "/stage/snapshot"], "Joint archive " + operation, variables);

  const cleanup: (() => void)[] = [];
  let failure: unknown;
  try {
    const tls = mkdtempSync(join(tmpdir(), "vibecatia-release-"));
    cleanup.unshift(() => {
      for (const file of ["privkey.pem", "fullchain.pem", "site.conf"]) rmSync(join(tls, file), { force: true });
      rmdirSync(tls);
    });
    const certificate = ["req", "-x509", "-nodes", "-days", "1", "-newkey", "rsa:2048", "-subj", "/CN=localhost",
      "-addext", "subjectAltName=IP:127.0.0.1"];
    if (process.platform === "win32") {
      const distro = env.VIBE_E2E_WSL_DISTRO;
      const wsl = distro ? ["-d", distro] : [];
      const directory = execute("wsl.exe", [...wsl, "--", "wslpath", "-a", tls.replaceAll("\\", "/")], "Resolve certificate directory");
      execute("wsl.exe", [...wsl, "--", "openssl", ...certificate, "-keyout", directory + "/privkey.pem",
        "-out", directory + "/fullchain.pem"], "Create loopback TLS certificate");
    } else {
      execute("openssl", [...certificate, "-keyout", join(tls, "privkey.pem"), "-out", join(tls, "fullchain.pem")], "Create loopback TLS certificate");
    }
    const config = readFileSync(new URL("deploy/nginx/vibecatia.conf", root), "utf8")
      .replace("vibecatia.example.com", "localhost")
      .replaceAll("/etc/ssl/vibecatia/", "/qa-tls/")
      .replace("127.0.0.1:8100", target + "-api-1:8100");
    writeFileSync(join(tls, "site.conf"), config);

    docker(["volume", "create", archive], "Create temporary archive volume");
    cleanup.unshift(() => docker(["volume", "rm", archive], "Remove temporary archive volume"));
    const created = backup("create", env);
    const verified = backup("verify", env);
    const objects = Number(verified.match(/ · (\d+) objects$/)?.[1] ?? 0);
    if (created.replace(/^create/, "verify") !== verified || objects < 2) {
      throw new Error("The archive must include both the uploaded source and the completed delivery.");
    }
    sql("CREATE DATABASE " + targetDatabase + " OWNER " + source.username);
    cleanup.unshift(() => sql("DROP DATABASE " + targetDatabase + " WITH (FORCE)"));
    bucket("create");
    cleanup.unshift(() => bucket("delete"));
    const restored = backup("restore", restoredEnv);
    if (restored.replace(/^restore/, "verify") !== verified) throw new Error("Restored archive differs from the verified archive.");
    cleanup.unshift(() => compose(["down", "--timeout", "8"]));
    compose(["up", "-d", "--no-build"]);
    let healthy = false;
    for (let attempt = 0; attempt < 20 && !healthy; attempt++) {
      try {
        compose(["exec", "-T", "api", "python", "-c",
          "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8100/api/health', timeout=2).close()"]);
        healthy = true;
      } catch {
        // The API may still be starting after the restored database is migrated.
      }
      if (!healthy) await new Promise(resolve => setTimeout(resolve, 500));
    }
    if (!healthy) throw new Error("The restored Linux API did not become healthy.");
    cleanup.unshift(() => {
      compose(["stop", "export-worker"]);
      compose(["exec", "-T", "api", "python", "-c", redisScript]);
    });

    const mounts = ["--mount", `type=bind,source=${tls},target=/qa-tls,readonly`,
      "--mount", `type=bind,source=${join(tls, "site.conf")},target=/etc/nginx/conf.d/default.conf,readonly`];
    const nginx = env.VIBE_E2E_NGINX_IMAGE!;
    docker(["run", "--rm", "--network", network, ...mounts, nginx, "nginx", "-t"], "Validate release Nginx configuration");
    const port = await loopbackPort();
    docker(["run", "--rm", "-d", "--network", network, "--name", proxy, "-p", `127.0.0.1:${port}:443`, ...mounts, nginx], "Start TLS gateway");
    cleanup.unshift(() => docker(["stop", proxy], "Stop isolated TLS gateway"));
    const address = docker(["port", proxy, "443"], "Read loopback TLS port").split(/\s+/)[0];
    await check("https://" + address);
  } catch (error) {
    failure = error;
  } finally {
    const cleanupErrors = [];
    for (const action of cleanup) {
      try { action(); } catch (error) { cleanupErrors.push(error); }
    }
    if (cleanupErrors.length) throw new AggregateError(failure ? [failure, ...cleanupErrors] : cleanupErrors, "Release fixture cleanup failed.");
    if (failure) throw failure;
  }
}
