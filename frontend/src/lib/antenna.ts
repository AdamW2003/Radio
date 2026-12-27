/** How long the antenna should be. */

/** Below this, the README recommends a long wire: a dipole would be too long. */
export const LOWEST_DIPOLE_HZ = 30e6;

/** Length of each leg of a dipole, meters: a quarter of the wavelength, less 5% for real wires. */
export const dipoleLeg = (hz: number): number => (0.95 * 299_792_458) / hz / 4;

/**
 * In centimeters, as on a tape measure. Millimeters only matter for the shortest ones, unless
 * `exact` asks for them.
 */
export function formatLeg(meters: number, exact = false): string {
  const cm = meters * 100;
  return `${cm.toFixed(exact || cm < 9.95 ? 1 : 0)} cm`;
}
