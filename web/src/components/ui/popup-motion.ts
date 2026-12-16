/**
 * Open/close motion for Base UI popups, as plain CSS transitions keyed on
 * Base UI's `data-starting-style` / `data-ending-style` attributes
 * (https://base-ui.com/react/handbook/animation). Base UI keeps a closing popup
 * mounted until its transitions end, so every state here transitions a property.
 */

const reduced = "motion-reduce:transition-none";

/** Dimmed overlay behind a modal dialog: fades in and out. */
export const BACKDROP_MOTION = `transition-opacity duration-100 ease-out ${reduced} data-starting-style:opacity-0 data-ending-style:opacity-0`;

/** Centered modal popup (dialog, alert dialog): fades and zooms from 95%. */
export const MODAL_MOTION = `transition-[opacity,scale] duration-100 ease-out ${reduced} data-starting-style:scale-95 data-starting-style:opacity-0 data-ending-style:scale-95 data-ending-style:opacity-0`;

/**
 * Anchored popup (popover, menu, select, tooltip, hover card, combobox): fades
 * and zooms from 95% around the anchor, and slides in 0.5rem from its side.
 * `data-instant` (tooltip/menu hand-off) skips the transition.
 */
export const POPUP_MOTION = `origin-(--transform-origin) transition-[opacity,scale,translate] duration-100 ease-out ${reduced} data-instant:transition-none data-starting-style:scale-95 data-starting-style:opacity-0 data-ending-style:scale-95 data-ending-style:opacity-0 data-[side=bottom]:data-starting-style:-translate-y-2 data-[side=inline-end]:data-starting-style:-translate-x-2 data-[side=inline-start]:data-starting-style:translate-x-2 data-[side=left]:data-starting-style:translate-x-2 data-[side=right]:data-starting-style:-translate-x-2 data-[side=top]:data-starting-style:translate-y-2`;
