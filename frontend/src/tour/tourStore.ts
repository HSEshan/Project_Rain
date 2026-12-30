import { create } from "zustand";
import { TOUR_STEPS, type TourStep } from "./steps";

/**
 * Which orientation step is showing.
 *
 * State only. Navigating between steps and measuring the target element are
 * effects, so they live in `TourOverlay` where the router hooks are available.
 * It never starts by itself: signing in to the demo starts it.
 */

interface TourStore {
  active: boolean;
  index: number;
  /** Steps whose target never appeared, so Back does not return to them. */
  skipped: string[];

  start: () => void;
  next: () => void;
  back: () => void;
  end: () => void;
  skipStep: (id: string) => void;

  currentStep: () => TourStep | undefined;
  isLast: () => boolean;
}

export const useTourStore = create<TourStore>((set, get) => ({
  active: false,
  index: 0,
  skipped: [],

  start: () => set({ active: true, index: 0, skipped: [] }),

  next: () => {
    const { index, skipped } = get();
    let next = index + 1;
    while (next < TOUR_STEPS.length && skipped.includes(TOUR_STEPS[next].id)) next++;
    if (next === TOUR_STEPS.length) get().end();
    else set({ index: next });
  },

  back: () => {
    const { index, skipped } = get();
    let previous = index - 1;
    while (previous >= 0 && skipped.includes(TOUR_STEPS[previous].id)) previous--;
    if (previous >= 0) set({ index: previous });
  },

  end: () => set({ active: false, index: 0 }),

  // A step is dropped rather than blocking the tour when its target is not on
  // the page — an account with no guilds has no channel list to point at.
  skipStep: (id) =>
    set((state) =>
      state.skipped.includes(id) ? state : { skipped: [...state.skipped, id] }
    ),

  currentStep: () => TOUR_STEPS[get().index],

  isLast: () => get().index >= TOUR_STEPS.length - 1,
}));

export const TOUR_STEP_COUNT = TOUR_STEPS.length;
