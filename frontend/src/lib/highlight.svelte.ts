/** Which aircraft, balloon, ship, satellite, channel, echo or sensor is highlighted, shared by the map or graph and the table. */

export class Highlight {
  /** Under the pointer, in either. */
  hovered = $state<string | null>(null);
  /** Has the keyboard focus in the table. */
  focused = $state<string | null>(null);
  /** Chosen with a click. */
  pinned = $state<string | null>(null);

  /**
   * The one to highlight. Pointing takes precedence while it lasts. What has left
   * the list doesn't count: the pointer may still be where one was.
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

/** Of an aircraft, by its address. */
export const highlight = new Highlight();
/** Of a balloon, by its serial number. */
export const balloonHighlight = new Highlight();
/** Of a ship, by its MMSI. */
export const shipHighlight = new Highlight();
/** Of a satellite, by its id, or of one of its passes. See `lib/satellites.ts`. */
export const satelliteHighlight = new Highlight();
/** Of a channel in the scanner, by its frequency. */
export const channelHighlight = new Highlight();
/** Of an echo of a meteor, by its id. */
export const echoHighlight = new Highlight();
/** Of a wireless sensor, by its key. */
export const sensorHighlight = new Highlight();
