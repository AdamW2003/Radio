/** The order of a table whose rows change by themselves. */

/**
 * Ids in the order to show. While `hold` is set, because someone is pointing at a row, rows stay
 * where they are; new ones are added below.
 */
export function keepOrder<T>(previous: readonly T[], sorted: readonly T[], hold: boolean): T[] {
  if (!hold) return [...sorted];
  const present = new Set(sorted);
  const kept = previous.filter((id) => present.has(id));
  const known = new Set(kept);
  return [...kept, ...sorted.filter((id) => !known.has(id))];
}
