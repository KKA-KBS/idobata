import fs from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import S3StorageService from "./s3StorageService.js";

describe("S3StorageService.saveFile", () => {
  afterEach(() => vi.restoreAllMocks());

  it("申告されたファイル名と Content-Type ではなく、判定した形式で保存する", async () => {
    const temp = path.join(os.tmpdir(), `s3-test-${process.pid}-${Date.now()}`);
    await fs.writeFile(temp, "GIF89a<script>");
    const service = new S3StorageService("bucket", "prefix");
    const send = vi.spyOn(service.client, "send").mockResolvedValue({});

    const key = await service.saveFile(
      {
        path: temp,
        originalname: "evil.html",
        mimetype: "text/html",
        detectedType: { ext: ".gif", mime: "image/gif" },
      },
      "profile-images",
      ".gif"
    );

    expect(key).toMatch(/^prefix\/profile-images\/[0-9a-f-]+\.gif$/);
    expect(send.mock.calls[0][0].input.ContentType).toBe("image/gif");
    await expect(fs.access(temp)).rejects.toThrow();
  });
});
