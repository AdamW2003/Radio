/** What the address of an aircraft tells: where it is registered and, for some, its registration. */

import { ADDRESS_BLOCKS } from "./countries";

/** Not for addresses that were made up by the sender ("~" in front). */
const numberOf = (icao: string): number | null =>
  /^[0-9A-F]{6}$/.test(icao) ? parseInt(icao, 16) : null;

/** The country that has assigned the address, or null. */
export function countryOf(icao: string): string | null {
  const n = numberOf(icao);
  if (n === null) return null;
  return ADDRESS_BLOCKS.find(([first, last]) => n >= first && n <= last)?.[2] ?? null;
}

const US_FIRST = 0xa00001;
/** After N99999. */
const US_CIVIL_END = 0xadf7c8;
const US_END = 0xb00000;
const LETTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ"; // no I or O

/** The last one or two letters of a registration, in alphabetical order; 0 is none. */
function suffix(n: number): string {
  if (n === 0) return "";
  const second = (n - 1) % 25;
  return LETTERS[Math.floor((n - 1) / 25)]! + (second ? LETTERS[second - 1]! : "");
}

/**
 * Registration of a civil aircraft from the United States. Addresses are given out in the order of
 * registrations: N1, N1A, N1AA to N1AZ, N1B, ..., N10, N10A, ..., N99999.
 */
export function usRegistration(icao: string): string | null {
  const n = numberOf(icao);
  if (n === null || n < US_FIRST || n >= US_CIVIL_END) return null;
  let rest = n - US_FIRST;
  let out = "N";
  // How many addresses there are for each first, second and third digit.
  for (const [i, size] of [101711, 10111, 951].entries()) {
    out += Math.floor(rest / size) + (i === 0 ? 1 : 0); // the first is never 0
    rest %= size;
    if (rest <= 600) return out + suffix(rest); // no further digit, but up to two letters
    rest -= 601;
  }
  // After a fourth digit, there is one letter or one digit.
  out += Math.floor(rest / 35);
  rest %= 35;
  if (rest === 0) return out;
  return out + (rest <= 24 ? LETTERS[rest - 1]! : rest - 25);
}

/** Addresses from the United States that aren't for civil aircraft. */
export function isUsMilitary(icao: string): boolean {
  const n = numberOf(icao);
  return n !== null && n >= US_CIVIL_END && n < US_END;
}
