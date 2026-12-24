/** Which aircraft is highlighted, shared by the map and the table. */

class Highlight {
  /** Under the pointer, on the map or in the table. */
  hovered = $state<string | null>(null);
  /** Has the keyboard focus in the table. */
  focused = $state<string | null>(null);
  /** Chosen with a click. */
  pinned = $state<string | null>(null);

  /**
   * The one to highlight. Pointing takes precedence while it lasts. Aircraft that have left
   * the list don't count: the pointer may still be where one was.
   */
  among(present: { has(icao: string): boolean }): string | null {
    const wanted = [this.hovered, this.focused, this.pinned];
    return wanted.find((icao) => icao !== null && present.has(icao)) ?? null;
  }

  enter(icao: string): void {
    this.hovered = icao;
  }

  leave(icao: string): void {
    if (this.hovered === icao) this.hovered = null;
  }

  toggle(icao: string): void {
    this.pinned = this.pinned === icao ? null : icao;
  }

  clear(): void {
    this.pinned = null;
  }
}

export const highlight = new Highlight();
