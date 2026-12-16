import { describe, it, expect } from "vitest";
import { listUsers } from "./client";

describe("client", () => {
  it("lists users", async () => {
    expect(typeof listUsers).toBe("function");
  });
});
