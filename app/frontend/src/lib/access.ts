/**
 * What this browser signed in with: full access, or restricted access, which
 * may search and download to the device only. Known before the app renders
 * (Gate) and fixed until the page reloads, as a new sign-in does. The server
 * decides what is allowed; this only leaves out what would be refused.
 */
export type Access = "full" | "restricted";

let current: Access = "full";

export function setAccess(access: Access): void {
  current = access;
}

export const isRestricted = () => current === "restricted";
