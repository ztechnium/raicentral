import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { apiGet, apiPost } from "@/lib/api";

const fetchMock = vi.fn();

beforeEach(() => {
  fetchMock.mockReset();
  fetchMock.mockImplementation(async () => ({
    ok: true,
    status: 200,
    headers: new Headers(),
    json: async () => [{ id: "b" }, { id: "a" }],
  }));
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("shared GET requests", () => {
  it("sends one request for the same path asked twice at once", async () => {
    const [first, second] = await Promise.all([apiGet("/v1/items"), apiGet("/v1/items")]);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(second.data).toEqual(first.data);
    expect(second.data).not.toBe(first.data);
  });

  it("does not cache: a later read goes to the server", async () => {
    await apiGet("/v1/items");
    await apiGet("/v1/items");
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("never joins a read that was sent before a write", async () => {
    const before = apiGet("/v1/items");
    await apiPost("/v1/items", {});
    const after = apiGet("/v1/items");
    await Promise.all([before, after]);
    expect(fetchMock).toHaveBeenCalledTimes(3);
  });

  it("does not join a request that has been waiting for long", async () => {
    vi.useFakeTimers();
    let release = () => {};
    const gate = new Promise<void>((resolve) => (release = resolve));
    const respond = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementationOnce(async () => {
      await gate;
      return respond();
    });
    const slow = apiGet("/v1/items");
    vi.advanceTimersByTime(500);
    const later = apiGet("/v1/items");
    release();
    await Promise.all([slow, later]);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it("gives every caller the error", async () => {
    fetchMock.mockImplementation(async () => ({
      ok: false,
      status: 500,
      headers: new Headers(),
      json: async () => ({ message: "boom" }),
    }));
    const results = await Promise.allSettled([apiGet("/v1/items"), apiGet("/v1/items")]);
    expect(results.map((result) => result.status)).toEqual(["rejected", "rejected"]);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });
});
