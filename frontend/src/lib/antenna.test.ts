import { describe, expect, it } from "vitest";
import { dipoleLeg, formatLeg } from "./antenna";

describe("length of each leg of a dipole", () => {
  it.each([
    [50e6, "142 cm"],
    [100e6, "71 cm"],
    [125e6, "57 cm"],
    [137.9e6, "52 cm"],
    [145.8e6, "49 cm"],
    [162e6, "44 cm"],
    [437.825e6, "16 cm"],
    [1090e6, "6.5 cm"],
  ])("is right for %d Hz", (hz, length) => {
    expect(formatLeg(dipoleLeg(hz))).toBe(length);
  });
});
