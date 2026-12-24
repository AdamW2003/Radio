/**
 * The order of the rows of a table in which someone is pointing at one: all stay where they were
 * in `previous`, those that have gone are left out, and new ones are added below.
 */
export function holdOrder<T>(previous: readonly T[], sorted: readonly T[]): T[] {
  const present = new Set(sorted);
  const kept = previous.filter((id) => present.has(id));
  const known = new Set(kept);
  return [...kept, ...sorted.filter((id) => !known.has(id))];
}
