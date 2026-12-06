import { describe, expect, it } from "vitest";
import { ReaderRepository } from "./storage";

describe("ReaderRepository", () => {
  it("keeps the previous library when replacing and restores it", async () => {
    const repository = await ReaderRepository.open(`reader-test-${crypto.randomUUID()}`);
    await repository.replaceLibrary([{ id: "a" }]);
    await repository.replaceLibrary([{ id: "b" }]);
    expect((await repository.getLibrary<{ id: string }>())?.books).toEqual([{ id: "b" }]);
    expect((await repository.getPreviousLibrary<{ id: string }>())?.books).toEqual([{ id: "a" }]);
    const restored = await repository.restorePreviousLibrary<{ id: string }>();
    expect(restored?.books).toEqual([{ id: "a" }]);
    expect((await repository.getLibrary<{ id: string }>())?.books).toEqual([{ id: "a" }]);
    repository.close();
  });
});
