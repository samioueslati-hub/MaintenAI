import { addDays, rangeFor, todayIn, validRange } from "./period";

// 23:30 UTC on 31 Dec is already 1 Jan in Tunis (UTC+1): the company's day counts.
const NOW = new Date("2026-12-31T23:30:00Z");

test("today is taken in the company time zone", () => {
  expect(todayIn("Africa/Tunis", NOW)).toBe("2027-01-01");
  expect(todayIn("UTC", NOW)).toBe("2026-12-31");
});

test("presets are inclusive day counts ending today", () => {
  expect(rangeFor({ preset: "7" }, "Africa/Tunis", NOW)).toEqual({ from: "2026-12-26", to: "2027-01-01" });
  expect(rangeFor({ preset: "30" }, "UTC", NOW)).toEqual({ from: "2026-12-02", to: "2026-12-31" });
  expect(rangeFor({ preset: "mtd" }, "UTC", NOW)).toEqual({ from: "2026-12-01", to: "2026-12-31" });
  expect(rangeFor({ preset: "custom", from: "2026-01-01", to: "2026-01-31" }, "UTC", NOW))
    .toEqual({ from: "2026-01-01", to: "2026-01-31" });
});

test("date arithmetic crosses months and leap days", () => {
  expect(addDays("2028-03-01", -1)).toBe("2028-02-29");
  expect(addDays("2026-12-31", 1)).toBe("2027-01-01");
});

test("custom ranges mirror the API limits", () => {
  expect(validRange("2026-01-01", "2026-12-31")).toBe(true);
  expect(validRange("2026-01-01", "2027-01-01")).toBe(true); // 366 days
  expect(validRange("2026-01-01", "2027-01-02")).toBe(false);
  expect(validRange("2026-02-01", "2026-01-01")).toBe(false);
  expect(validRange(undefined, "2026-01-01")).toBe(false);
});
