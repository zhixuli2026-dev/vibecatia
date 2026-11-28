import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { readFile } from "node:fs/promises";
import { randomUUID } from "node:crypto";
import { button, enter, newPart, requireTestDeployment, save } from "./support";

const expired = `
import os,sys,psycopg
from uuid import UUID
from arq.constants import in_progress_key_prefix
from redis import Redis
identifier = sys.argv[1]
with psycopg.connect(os.environ['VIBECATIA_DATABASE_URL']) as connection:
    row = connection.execute(
        "UPDATE export_jobs SET lease_until=now()-interval '1 second' WHERE id=%s AND status='running' RETURNING attempt_id",
        (UUID(identifier),),
    ).fetchone()
    assert row is not None
cache = Redis.from_url(os.environ['VIBECATIA_REDIS_URL'])
cache.delete(in_progress_key_prefix + os.environ['VIBECATIA_EXPORT_QUEUE'] + ':' + identifier)
`;

test("E19 cancels queued and running exports and resumes the pinned STEP after worker restart", async ({ page, request }) => {
  const fixture = process.env.VIBE_TEST_COMPOSE;
  test.skip(!fixture || !/^vibecatia-qa-[a-f0-9]{12}$/.test(fixture), "Requires a dedicated disposable Compose environment.");
  test.setTimeout(220_000);
  function compose(...args: string[]) {
    return execFileSync("docker", ["compose", "--project-name", fixture!, "--env-file", ".env.example", ...args], {
      cwd: new URL("../../", import.meta.url), env: process.env, encoding: "utf8", windowsHide: true, timeout: 30_000,
    }).trim();
  }
  expect(compose("port", "api", "8100")).toBe(new URL(process.env.VIBE_TEST_URL!).host);
  await enter(page);
  const id = await newPart(page, "E19 导出任务 " + randomUUID().slice(0, 8));
  await button(page, "安装板模板").click();
  await save(page, id, 1);
  const headers = { Authorization: "Bearer " + requireTestDeployment() };
  const path = "/api/projects/" + id + "/export-jobs/";

  async function queue(actor: Page) {
    const scheduled = actor.waitForResponse(result => result.request().method() === "POST" &&
      result.url().endsWith("/revisions/1/export-jobs"), { timeout: 20_000 });
    await button(actor, "导出当前修订 STEP").click();
    const reply = await scheduled;
    expect(reply.status()).toBe(202);
    return reply.json();
  }
  async function status(client: APIRequestContext, job: string) {
    const reply = await client.get(path + job, { headers, timeout: 2500, maxRetries: 2 });
    expect(reply.ok()).toBe(true);
    return (await reply.json()).status;
  }

  try {
    compose("stop", "export-worker");
    const queued = await queue(page);
    expect(await status(request, queued.id)).toBe("queued");
    await page.getByRole("region", { name: "导出任务" }).getByRole("button", { name: "取消", exact: true }).click();
    await expect.poll(() => status(request, queued.id)).toBe("cancelled");
    expect((await request.get(path + queued.id + "/file", { headers })).status()).toBe(409);

    compose("start", "export-worker");
    const running = await queue(page);
    await expect.poll(() => status(request, running.id), { timeout: 15_000, intervals: [35, 70, 140] }).toBe("running");
    const stopped = await request.post(path + running.id + "/cancel", { headers, data: {} });
    expect((await stopped.json()).status).toBe("cancelled");
    expect((await request.get(path + running.id + "/file", { headers })).status()).toBe(409);

    const interrupted = await queue(page);
    await expect.poll(() => status(request, interrupted.id), { timeout: 15_000, intervals: [35, 70, 140] }).toBe("running");
    compose("kill", "export-worker");
    compose("exec", "-T", "api", "python", "-c", expired, interrupted.id);
    compose("up", "-d", "--no-build", "--no-deps", "export-worker");
    await expect.poll(() => status(request, interrupted.id), { timeout: 40_000 }).toBe("succeeded");
    await page.reload();
    await button(page, "打开列表").click();
    await page.getByLabel("打开项目", { exact: true }).selectOption(id);
    const pending = page.waitForEvent("download");
    await page.getByRole("region", { name: "导出任务" }).getByRole("button", { name: "下载", exact: true }).click();
    const file = await pending;
    const bytes = await readFile((await file.path())!);
    expect(bytes.subarray(0, 13).toString()).toBe("ISO-10303-21;");
    expect(await status(request, queued.id)).toBe("cancelled");
    expect(await status(request, running.id)).toBe("cancelled");
  } finally {
    compose("up", "-d", "--no-build", "--no-deps", "export-worker");
  }
});
