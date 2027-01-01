// MongoDB の集計の命令（$lookup、$unwind、$sample）と distinct を使う処理を、本物のデータベースで確かめる。
// チャットは、関連する意見の取り出しに失敗しても返答を続ける（画面にはエラーが出ない）。
// 互換のデータベース（DocumentDB など）に替えたとき気づけるよう、AI に渡した文章の中身まで見る。

import request from "supertest";
import { afterAll, beforeAll, beforeEach, expect, it, vi } from "vitest";

vi.mock("../../services/llmService.js", async (importOriginal) => {
  const original = await importOriginal();
  const { fakeCallLLM } = await import("./fakeLlm.js");
  return { ...original, callLLM: fakeCallLLM };
});
vi.mock("../../services/socketService.js", () => ({
  emitNewExtraction: vi.fn(),
  emitExtractionUpdate: vi.fn(),
}));

import QuestionLink from "../../models/QuestionLink.js";
import { FAKE, calls, resetFakeLlm } from "./fakeLlm.js";
import {
  DB_STARTUP_TIMEOUT,
  clearDb,
  createTheme,
  loginAsAdmin,
  setTestEnv,
  startDb,
  stopDb,
  waitFor,
} from "./helpers.js";

setTestEnv();
const { default: app } = await import("../../app.js");

beforeAll(startDb, DB_STARTUP_TIMEOUT);
afterAll(stopDb);
beforeEach(async () => {
  await clearDb();
  resetFakeLlm();
});

it("重要論点に結び付いた意見を、チャットの AI とトップページ・論点の画面に渡す", async () => {
  const auth = await loginAsAdmin(app);
  const themeId = await createTheme(app, auth);
  const chat = (body) =>
    request(app)
      .post(`/api/themes/${themeId}/chat/messages`)
      .send({ message: "広場で休めません", ...body })
      .expect(200);

  await chat({ userId: "user-a" });
  await waitFor(() => calls.some((call) => call.kind === "extraction"));
  await request(app)
    .post(`/api/themes/${themeId}/generate-questions`)
    .set("Authorization", auth)
    .expect(202);
  await waitFor(async () => (await QuestionLink.countDocuments()) >= 2);
  const { questionId } = await QuestionLink.findOne().lean();

  // 参加人数は distinct で数える。このあとのチャットも抽出されて人数が増えるので、先に確かめる
  const details = await request(app)
    .get(`/api/themes/${themeId}/questions/${questionId}/details`)
    .expect(200);
  expect(JSON.stringify(details.body)).toContain(FAKE.problem);
  expect(details.body.participantCount).toBe(1);

  // 論点を開いたチャット（$match、$sort、$limit、$lookup、$unwind）と、テーマのチャット（$sample）
  for (const body of [
    { userId: "user-b", context: "question", questionId: String(questionId) },
    { userId: "user-c" },
  ]) {
    calls.length = 0;
    await chat(body);
    const { prompt } = calls.find((call) => call.kind === "chat");
    expect(prompt).toContain(FAKE.question);
    expect(prompt).toContain(FAKE.problem);
    expect(prompt).toContain(FAKE.solution);
  }

  await request(app).get("/api/top-page-data").expect(200);
});
