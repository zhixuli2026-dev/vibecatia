import { expect, type APIRequestContext, type Page } from "@playwright/test";

export function requireTestDeployment() {
  const { VIBE_TEST_URL, VIBE_TEST_OWNER } = process.env;
  if (!VIBE_TEST_URL || !VIBE_TEST_OWNER) throw new Error("Set VIBE_TEST_URL and VIBE_TEST_OWNER for an isolated acceptance deployment.");
  return VIBE_TEST_OWNER;
}

export async function enter(page: Page) {
  const token = requireTestDeployment();
  await page.addInitScript(value => sessionStorage.setItem("vibecatia-token", value), token);
  await page.goto("/");
  await expect(page.getByRole("button", { name: "断开连接", exact: true })).toBeVisible();
}

export function button(page: Page, name: string) {
  return page.getByRole("button", { name, exact: true });
}

export function designTurns(page: Page) {
  return page.getByRole("list", { name: "设计消息" }).locator(":scope > .conversation-turn");
}

export async function newPart(page: Page, name: string) {
  await page.getByRole("textbox", { name: "新项目名称" }).fill(name);
  await button(page, "新建").click();
  const selector = page.getByLabel("打开项目", { exact: true });
  await expect(page.locator(".project-heading")).toHaveText(name);
  return await selector.inputValue();
}

export async function revision(request: APIRequestContext, id: string, revisionNumber: number) {
  const response = await request.get(`/api/projects/${id}/revisions/${revisionNumber}`, {
    headers: { Authorization: "Bearer " + requireTestDeployment() },
    maxRetries: 2,
  });
  expect(response.ok()).toBe(true);
  return response.json();
}

export async function save(page: Page, id: string, number: number) {
  await button(page, "保存修订").click();
  await expect(page.getByRole("banner").getByText("已保存 · 修订 " + number, { exact: true })).toBeVisible({ timeout: 25_000 });
  return revision(page.request, id, number);
}
