/** Which row of a table is highlighted, shared with the map or graph beside it. */

class Highlight {
  /** Under the pointer, in either of them. */
  hovered = $state<string | null>(null);
  /** Has the keyboard focus in the table. */
  focused = $state<string | null>(null);
  /** Chosen with a click. */
  pinned = $state<string | null>(null);

  /**
   * The one to highlight. Pointing takes precedence while it lasts. Those that have left the
   * list don't count: the pointer may still be where one was.
   */
  among(present: { has(id: string): boolean }): string | null {
    const wanted = [this.hovered, this.focused, this.pinned];
    return wanted.find((id) => id !== null && present.has(id)) ?? null;
  }

  enter(id: string): void {
    this.hovered = id;
  }

  leave(id: string): void {
    if (this.hovered === id) this.hovered = null;
  }

  toggle(id: string): void {
    this.pinned = this.pinned === id ? null : id;
  }

  clear(): void {
    this.pinned = null;
  }
}

/** Aircraft, by address. */
export const highlight = new Highlight();

/** Channels found by the scanner, by frequency in Hz. */
export const channelHighlight = new Highlight();
