// 自前のマルチテナントの境界と、管理者の入口（/admin/api）を、本物の Express と MongoDB で確かめる。

import request from "supertest";
import {
  afterAll,
  beforeAll,
  beforeEach,
  describe,
  expect,
  it,
  vi,
} from "vitest";

vi.mock("../../services/llmService.js", async (importOriginal) => {
  const original = await importOriginal();
  const { fakeCallLLM } = await import("./fakeLlm.js");
  return { ...original, callLLM: fakeCallLLM };
});
vi.mock("../../services/socketService.js", () => ({
  emitNewExtraction: vi.fn(),
  emitExtractionUpdate: vi.fn(),
}));

const MEMBERSHIPS = {
  "admin-a": [["tenant-a", "tenant-admin"]],
  "member-a": [["tenant-a", "member"]],
  "member-a2": [["tenant-a", "member"]],
  "admin-b": [["tenant-b", "tenant-admin"]],
};
vi.mock("@aws-sdk/client-dynamodb", () => ({
  DynamoDBClient: class {
    async send({ input }) {
      const sub = input.ExpressionAttributeValues[":sub"].S;
      return {
        Items: (MEMBERSHIPS[sub] || []).map(([tenantId, role]) => ({
          tenantId: { S: tenantId },
          role: { S: role },
        })),
      };
    }
  },
  QueryCommand: class {
    constructor(input) {
      this.input = input;
    }
  },
}));

import Theme from "../../models/Theme.js";
import {
  DB_STARTUP_TIMEOUT,
  clearDb,
  setTestEnv,
  startDb,
  stopDb,
} from "./helpers.js";

setTestEnv();
process.env.MEMBERSHIPS_TABLE = "test-memberships";
const { default: app } = await import("../../app.js");

beforeAll(startDb, DB_STARTUP_TIMEOUT);
afterAll(stopDb);
beforeEach(clearDb);

// ALB が付けるヘッダー。中身は署名を確かめずに読まれるので、外から送られた偽物とも同じ形になる
const as = (sub) => {
  const payload = Buffer.from(
    JSON.stringify({ sub, email: `${sub}@example.com` })
  ).toString("base64url");
  return {
    "x-amzn-oidc-identity": sub,
    "x-amzn-oidc-data": `h.${payload}.s`,
  };
};

const theme = (title) => ({ title, slug: title, isActive: true });

async function createThemeAs(sub, title) {
  const res = await request(app)
    .post("/admin/api/themes")
    .set(as(sub))
    .send(theme(title))
    .expect(201);
  return res.body._id;
}

describe("管理者の入口", () => {
  it("管理者は /admin/api からテーマを作れて、自分のテナントに入る", async () => {
    const id = await createThemeAs("admin-a", "plaza");
    expect((await Theme.findById(id)).tenantId).toBe("tenant-a");
  });

  it("/api では、管理者のヘッダーが付いていても管理操作を断る", async () => {
    const id = await createThemeAs("admin-a", "plaza");
    const headers = as("admin-a");
    const attempts = [
      request(app).post("/api/themes").send(theme("x")),
      request(app).put(`/api/themes/${id}`).send({ title: "x" }),
      request(app).delete(`/api/themes/${id}`),
      request(app).post(`/api/themes/${id}/generate-questions`),
      request(app).post(`/api/themes/${id}/import/generic`).send({}),
      request(app).post(`/api/themes/${id}/embeddings/generate`),
      request(app)
        .patch(`/api/themes/${id}/questions/${id}/visibility`)
        .send({ isVisible: false }),
      request(app).put("/api/site-config").send({ title: "x" }),
      request(app).post("/api/auth/users").send({}),
    ];
    for (const attempt of attempts) {
      const res = await attempt.set(headers);
      expect([401, 403]).toContain(res.status);
    }
    expect(await Theme.countDocuments({})).toBe(1);
  });

  it("/api に送ったヘッダーで、管理者の入口から来たと偽れない", async () => {
    for (const path of ["/api/admin/api/themes", "/api/../admin/api/themes"]) {
      const res = await request(app)
        .post(path)
        .set({ ...as("admin-a"), "x-original-url": "/admin/api/themes" })
        .send(theme("x"));
      expect(res.status).toBeGreaterThanOrEqual(400);
    }
  });

  it("一般メンバーは /admin/api からでも管理操作できない", async () => {
    const id = await createThemeAs("admin-a", "plaza");
    await request(app)
      .post("/admin/api/themes")
      .set(as("member-a"))
      .send(theme("x"))
      .expect(403);
    await request(app)
      .post(`/admin/api/themes/${id}/generate-questions`)
      .set(as("member-a"))
      .expect(403);
  });

  it("ヘッダーが無ければ、どちらの入口も断る", async () => {
    await request(app).get("/api/themes").expect(401);
    await request(app).post("/admin/api/themes").send(theme("x")).expect(401);
  });
});

describe("テナントの分離", () => {
  it("他のテナントのテーマは見えず、同じ名前のテーマを作れる", async () => {
    const id = await createThemeAs("admin-a", "plaza");
    await createThemeAs("admin-b", "plaza");
    const list = await request(app).get("/api/themes").set(as("member-a"));
    expect(list.body.map((row) => row._id)).toEqual([id]);
    await request(app).get(`/api/themes/${id}`).set(as("admin-b")).expect(404);
    await request(app).delete(`/admin/api/themes/${id}`).set(as("admin-b"));
    expect(await Theme.findById(id)).not.toBeNull();
  });

  it("所属していないテナントを x-tenant-id で指定できない", async () => {
    await request(app)
      .get("/api/themes")
      .set({ ...as("member-a"), "x-tenant-id": "tenant-b" })
      .expect(403);
  });
});

describe("チャットの本人確認", () => {
  it("他人の userId を名乗ってもスレッドを読めない", async () => {
    const id = await createThemeAs("admin-a", "plaza");
    const sent = await request(app)
      .post(`/api/themes/${id}/chat/messages`)
      .set(as("member-a"))
      .send({ message: "こんにちは" })
      .expect(200);
    const base = `/api/themes/${id}/chat/threads/${sent.body.threadId}`;
    for (const kind of ["messages", "extractions"]) {
      await request(app).get(`${base}/${kind}`).set(as("member-a")).expect(200);
      await request(app)
        .get(`${base}/${kind}`)
        .query({ userId: "member-a" })
        .set(as("member-a2"))
        .expect(403);
    }
  });
});
