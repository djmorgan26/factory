import { expect, test } from "@playwright/test";

test("someone can ask a question", async ({ page }) => {
  await page.goto("/");
  await page.getByLabel("Question").fill("journey");
  await page.getByRole("button", { name: "Ask" }).click();
  await expect(page.getByRole("status")).toHaveText("We will answer soon");
});
