import { create } from "zustand";
import { api } from "@/lib/client";
import { errorMessage } from "@/lib/api";
import type { DecisionModel } from "@/lib/types";
import { recommendedPlan, useDecisionStore } from "./decisionStore";
import { useTwinStore } from "./twinStore";

/**
 * The guided demo: a five-step walk through the one loop NEXUS exists for
 * (mirror the operation, rehearse fixes in forked copies, execute only what wins).
 *
 * It drives the same public API a visitor would click through by hand, so every number the
 * tour shows comes from a real decision record, never from canned copy.
 */

export type GuideMode = "closed" | "welcome" | "tour";
export type GuideHighlight = "breach" | "faults" | null;

export const TOUR_STEPS = ["twin", "scene", "incident", "decision", "executed"] as const;
export type TourStep = (typeof TOUR_STEPS)[number];

const SEEN_KEY = "nexus.guide.seen.v1";

/** The scenario: an ordinary first-come-first-served warehouse, then a robot failure during a demand rise. */
export const DEMO = {
  scale: "small",
  seed: 42,
  strategy: "baseline",
  robot: "R07",
  demandMultiplier: 1.4,
  horizonMin: 90,
  /** reference + the two strongest playbooks: enough to make the point, light enough for a small server */
  candidates: 3,
  watchSpeed: 20,
  /** while the decision is computed the floor barely moves, so the plan lands on the situation it was made for */
  thinkSpeed: 2,
  recoverSpeed: 50,
} as const;

interface GuideState {
  mode: GuideMode;
  step: TourStep;
  busy: boolean;
  error: string | null;
  decisionId: string | null;
  /** decisions that already existed when the incident was injected */
  knownDecisionIds: string[];
  highlight: GuideHighlight;

  /** Show the welcome card on a first visit. */
  maybeWelcome(): void;
  openWelcome(): void;
  startTour(): void;
  close(): void;
  /** Step 2: reset the twin to an ordinary first-come-first-served warehouse. */
  setScene(): Promise<void>;
  /** Step 3: fail a robot and raise demand. */
  breakIt(): Promise<void>;
  /** Step 4: run the agent pipeline and open the decision. */
  decide(): Promise<void>;
  /** A decision made with the regular control (not the tour button) also moves the tour on. */
  adoptDecision(id: string): void;
  /** Step 5: approve if the policy asks for it, then execute the recommended plan. */
  execute(): Promise<void>;
}

function markSeen(): void {
  try {
    window.localStorage.setItem(SEEN_KEY, "1");
  } catch {
    /* private mode: the welcome card simply shows again next visit */
  }
}

function hasSeen(): boolean {
  try {
    return window.localStorage.getItem(SEEN_KEY) === "1";
  } catch {
    return false;
  }
}

export const useGuideStore = create<GuideState>((set, get) => ({
  mode: "closed",
  step: "twin",
  busy: false,
  error: null,
  decisionId: null,
  knownDecisionIds: [],
  highlight: null,

  maybeWelcome() {
    if (typeof window === "undefined" || get().mode !== "closed") return;
    if (!hasSeen()) set({ mode: "welcome" });
  },

  openWelcome() {
    set({ mode: "welcome", error: null });
  },

  startTour() {
    markSeen();
    useDecisionStore.getState().closeDrawer();
    set({ mode: "tour", step: "twin", busy: false, error: null, decisionId: null, highlight: "breach" });
  },

  close() {
    markSeen();
    set({ mode: "closed", busy: false, error: null, highlight: null });
  },

  async setScene() {
    if (get().busy) return;
    set({ busy: true, error: null });
    const twin = useTwinStore.getState();
    const reset = await twin.control({ action: "reset", scale: DEMO.scale, seed: DEMO.seed, strategy: DEMO.strategy, autopilot: false });
    if (!reset) {
      set({ busy: false, error: useTwinStore.getState().lastError ?? "The twin did not answer. Try again in a few seconds." });
      return;
    }
    await twin.control({ action: "start", ticks_per_second: DEMO.watchSpeed });
    set({ busy: false, step: "scene", highlight: "faults" });
  },

  async breakIt() {
    if (get().busy) return;
    set({ busy: true, error: null });
    try {
      const twin = useTwinStore.getState();
      const failure = await api.injectEvent({
        type: "ROBOT_FAILURE",
        entity_id: DEMO.robot,
        payload: { cause: "motor_fault", recovery_ticks: 2700, recovery_min: 45 },
      });
      twin.pushEvent(failure);
      const demand = await api.injectEvent({ type: "DEMAND_CHANGED", entity_id: null, payload: { multiplier: DEMO.demandMultiplier } });
      twin.pushEvent(demand);
      twin.selectRobot(DEMO.robot);
      set({
        busy: false,
        step: "incident",
        highlight: "breach",
        knownDecisionIds: useDecisionStore.getState().decisions.map((x) => x.id),
      });
    } catch (e) {
      set({ busy: false, error: errorMessage(e) });
    }
  },

  async decide() {
    if (get().busy) return;
    set({ busy: true, error: null });
    const decisions = useDecisionStore.getState();
    const twin = useTwinStore.getState();
    await twin.control({ action: "speed", ticks_per_second: DEMO.thinkSpeed });
    const d = await decisions.create({ trigger: `guided demo: ${DEMO.robot} failure + demand x${DEMO.demandMultiplier}`, horizon_min: DEMO.horizonMin, candidates: DEMO.candidates });
    if (!d) {
      await twin.control({ action: "speed", ticks_per_second: DEMO.watchSpeed });
      set({ busy: false, error: useDecisionStore.getState().error ?? "The agent pipeline did not answer. Try again." });
      return;
    }
    decisions.openDrawer(d.id);
    set({ busy: false, step: "decision", decisionId: d.id, highlight: null });
  },

  adoptDecision(id) {
    if (get().mode !== "tour" || get().step !== "incident" || get().busy) return;
    useDecisionStore.getState().openDrawer(id);
    set({ step: "decision", decisionId: id, highlight: null });
  },

  async execute() {
    if (get().busy) return;
    const id = get().decisionId;
    if (!id) return;
    set({ busy: true, error: null });
    const decisions = useDecisionStore.getState();
    let d: DecisionModel | null = decisions.decisions.find((x) => x.id === id) ?? null;
    const planId = recommendedPlan(d)?.id ?? null;
    if (d?.status === "proposed") d = await decisions.act(id, { action: "approve", plan_id: planId, note: "guided demo" });
    if (d?.status === "approved") d = await decisions.act(id, { action: "execute", plan_id: planId, note: "guided demo" });
    if (!d || d.status !== "executed") {
      set({ busy: false, error: useDecisionStore.getState().error ?? "The plan could not be executed. You can still approve it in the panel on the right." });
      return;
    }
    const twin = useTwinStore.getState();
    await twin.control({ action: "speed", ticks_per_second: DEMO.recoverSpeed });
    void twin.loadWorld(true);
    set({ busy: false, step: "executed", highlight: "breach" });
  },
}));

export function guideDecision(id: string | null, decisions: DecisionModel[]): DecisionModel | null {
  return id ? (decisions.find((d) => d.id === id) ?? null) : null;
}
