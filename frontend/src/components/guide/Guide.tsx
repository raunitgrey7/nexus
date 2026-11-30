"use client";

import { useEffect, type ReactNode } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { ArrowRight, BrainCircuit, Check, Compass, Play, RotateCcw, X, Zap } from "lucide-react";
import { useShallow } from "zustand/react/shallow";
import { Button } from "@/components/ui/Button";
import { RiskBadge } from "@/components/ui/Badge";
import { Elapsed } from "@/components/ui/State";
import { fixed, pct } from "@/lib/format";
import { recommendedPlan, useDecisionStore } from "@/store/decisionStore";
import { DEMO, TOUR_STEPS, guideDecision, useGuideStore, type TourStep } from "@/store/guideStore";
import { useTwinStore } from "@/store/twinStore";

const LOOP: { n: string; title: string; body: string }[] = [
  {
    n: "1",
    title: "Mirror",
    body: "Every robot, order and shelf is tracked as a stream of events, so the copy on screen always matches the operation.",
  },
  {
    n: "2",
    title: "Rehearse",
    body: "When something breaks, NEXUS forks that copy and plays each candidate fix forward in simulation.",
  },
  {
    n: "3",
    title: "Decide",
    body: "Only a plan that wins in simulation and passes the risk checks can be executed. Nothing moves on a guess.",
  },
];

function Welcome() {
  const { startTour, close } = useGuideStore(useShallow((s) => ({ startTour: s.startTour, close: s.close })));
  const router = useRouter();
  const pathname = usePathname();
  const begin = () => {
    if (pathname !== "/") router.push("/");
    startTour();
  };
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-bg/75 p-4 backdrop-blur-sm" role="dialog" aria-modal="true" aria-labelledby="guide-title">
      <div className="fade-in w-full max-w-[640px] rounded-lg border border-border bg-panel shadow-2xl">
        <div className="flex items-start gap-3 border-b border-border px-5 py-4">
          <span className="mt-1.5 inline-block h-2.5 w-2.5 shrink-0 rounded-sm bg-accent shadow-[0_0_10px_#22d3ee]" />
          <div className="min-w-0 flex-1">
            <div className="label">Welcome to NEXUS</div>
            <h1 id="guide-title" className="mt-1 text-[19px] font-semibold leading-snug text-text">
              A live copy of a warehouse that an AI can rehearse on before anything moves.
            </h1>
          </div>
          <Button size="xs" variant="ghost" icon={<X size={14} />} onClick={close} aria-label="Close" />
        </div>
        <div className="px-5 py-4">
          <p className="text-[13px] leading-relaxed text-muted">
            An ordinary system tells you <span className="num text-text">Robot R07 offline</span>. NEXUS tells you what that will cost in late orders, tests
            several fixes on a copy of the warehouse, and recommends the one that worked.
          </p>
          <ol className="mt-4 grid gap-2 sm:grid-cols-3">
            {LOOP.map((s) => (
              <li key={s.n} className="rounded-md border border-border bg-bg p-3">
                <div className="flex items-center gap-2">
                  <span className="num flex h-5 w-5 items-center justify-center rounded-full border border-accent/50 text-[11px] text-accent">{s.n}</span>
                  <span className="text-xs font-semibold text-text">{s.title}</span>
                </div>
                <p className="mt-1.5 text-[11.5px] leading-relaxed text-muted">{s.body}</p>
              </li>
            ))}
          </ol>
          <div className="mt-5 flex flex-wrap items-center gap-2">
            <Button size="md" variant="primary" icon={<Play size={13} />} onClick={begin}>
              Run the 3-minute guided demo
            </Button>
            <Button size="md" variant="ghost" onClick={close}>
              Explore on my own
            </Button>
          </div>
          <p className="mt-3 text-[11px] leading-relaxed text-dim">
            The demo drives the real engine: it resets the shared twin, breaks it, and shows the decision NEXUS actually computes. Reopen this any time with
            Guide in the top bar.
          </p>
        </div>
      </div>
    </div>
  );
}

function Fact({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="rounded border border-border bg-bg px-2 py-1.5">
      <div className="label">{label}</div>
      <div className="num mt-0.5 text-[15px] leading-tight text-text">{children}</div>
    </div>
  );
}

function StepBody({ step }: { step: TourStep }) {
  const { busy, setScene, breakIt, decide, execute, close, decisionId } = useGuideStore(
    useShallow((s) => ({
      busy: s.busy,
      setScene: s.setScene,
      breakIt: s.breakIt,
      decide: s.decide,
      execute: s.execute,
      close: s.close,
      decisionId: s.decisionId,
    })),
  );
  const decision = useDecisionStore((s) => guideDecision(decisionId, s.decisions));
  const liveBreach = useTwinStore((s) => s.kpis?.sla_breach_rate_projected);
  const strategy = useTwinStore((s) => s.status?.strategy);

  if (step === "twin") {
    return (
      <>
        <h2 className="text-[15px] font-semibold text-text">This is the live twin</h2>
        <p className="mt-1.5 text-xs leading-relaxed text-muted">
          Each glowing capsule is a robot. The blocks are shelves, the letters are storage zones and the amber pads are loading docks. Orders arrive, robots
          pick them and carry them to a dock.
        </p>
        <p className="mt-1.5 text-xs leading-relaxed text-muted">
          The bar on top is the health of the operation. The one number to watch is <span className="font-semibold text-text">Predicted SLA breach</span>:
          the share of orders expected to miss their deadline.
        </p>
        <div className="mt-3 flex items-center gap-2">
          <Button size="sm" variant="primary" icon={<RotateCcw size={12} />} loading={busy} onClick={() => void setScene()}>
            Set the scene
          </Button>
          <span className="text-[11px] text-dim">resets the twin to a fresh shift</span>
        </div>
      </>
    );
  }
  if (step === "scene") {
    return (
      <>
        <h2 className="text-[15px] font-semibold text-text">An ordinary warehouse</h2>
        <p className="mt-1.5 text-xs leading-relaxed text-muted">
          The twin now dispatches the way most warehouses do: first come, first served, nearest free robot. No optimizer and no AI. On a calm morning that is
          enough, and the breach number stays near zero.
        </p>
        <p className="mt-1.5 text-xs leading-relaxed text-muted">Now give it a bad day: robot {DEMO.robot} breaks down while demand rises by 40%.</p>
        <div className="mt-3">
          <Button size="sm" variant="danger" icon={<Zap size={12} />} loading={busy} onClick={() => void breakIt()}>
            Break it
          </Button>
        </div>
      </>
    );
  }
  if (step === "incident" && busy) {
    return (
      <>
        <h2 className="text-[15px] font-semibold text-text">Rehearsing the next {DEMO.horizonMin} minutes, plan by plan</h2>
        <p className="mt-1.5 text-xs leading-relaxed text-muted">
          Each candidate plan gets its own copy of the twin and is played forward {DEMO.horizonMin} minutes, tick by tick. The live floor is not touched, and it is slowed down while NEXUS thinks.
        </p>
        <ol className="mt-2 flex flex-col gap-1 text-xs text-muted">
          <li>
            <span className="num text-accent">1</span> Fork the twin once per plan
          </li>
          <li>
            <span className="num text-accent">2</span> Simulate every fork to the end of the horizon
          </li>
          <li>
            <span className="num text-accent">3</span> Score the outcomes and run the risk checks
          </li>
        </ol>
        <div className="mt-3 flex items-center gap-2 rounded border border-violet/40 bg-violet/10 px-2 py-1.5 text-[11px] text-violet">
          <span className="h-2 w-2 shrink-0 animate-ping rounded-full bg-violet" />
          <span>Working</span>
          <Elapsed className="ml-auto" />
        </div>
        <p className="mt-2 text-[11px] leading-relaxed text-dim">
          This public demo runs on a free server with a tenth of a CPU core, so it needs a little over a minute. On a laptop the same decision takes about 2
          seconds.
        </p>
      </>
    );
  }
  if (step === "incident") {
    return (
      <>
        <h2 className="text-[15px] font-semibold text-text">
          {DEMO.robot} is down and demand is up 40%
        </h2>
        <p className="mt-1.5 text-xs leading-relaxed text-muted">
          {DEMO.robot} is the pulsing red capsule with the white ring. An ordinary system stops here with an alert. The real question is what this will cost over
          the next 90 minutes, and what to do about it.
        </p>
        <p className="mt-1.5 text-xs leading-relaxed text-muted">
          NEXUS answers by forking this warehouse, trying each candidate plan in its own copy, and comparing the outcomes.
        </p>
        <div className="mt-3 flex items-center gap-2">
          <Button size="sm" variant="violet" icon={<BrainCircuit size={12} />} loading={busy} onClick={() => void decide()}>
            Ask NEXUS to decide
          </Button>
        </div>
      </>
    );
  }
  if (step === "decision") {
    const rec = recommendedPlan(decision);
    const base = decision?.baseline?.kpis;
    const plan = rec?.simulation?.kpis;
    const total = decision?.timings?.total_ms;
    return (
      <>
        <h2 className="text-[15px] font-semibold text-text">The decision, with the evidence</h2>
        <div className="mt-2 grid grid-cols-2 gap-1.5">
          <Fact label="Late orders if nothing is done">
            <span className="text-bad">{pct(base?.sla_breach_rate_projected)}</span>
          </Fact>
          <Fact label="Late orders with the plan">
            <span className="text-good">{pct(plan?.sla_breach_rate_projected)}</span>
          </Fact>
          <Fact label="Average fulfilment">
            {base ? fixed(base.avg_fulfillment_min) : "?"} <span className="text-dim">to</span> {plan ? fixed(plan.avg_fulfillment_min) : "?"} min
          </Fact>
          <Fact label="Plans rehearsed">
            {decision?.candidates_evaluated ?? "?"}
            {total !== undefined && <span className="text-[11px] text-dim"> in {(total / 1000).toFixed(1)} s</span>}
          </Fact>
        </div>
        <p className="mt-2 text-xs leading-relaxed text-muted">
          Recommended: <span className="font-semibold text-text">{rec?.name ?? "no plan"}</span>{" "}
          <span className="inline-flex translate-y-[1px]">
            <RiskBadge level={rec?.risk?.level} />
          </span>
          . Every figure here comes from simulating that plan in a forked copy of this warehouse. The panel on the right has all candidates and the risk
          report.
        </p>
        <p className="mt-1.5 text-xs leading-relaxed text-muted">Nothing has changed in the warehouse yet. Execution is a separate, deliberate step.</p>
        <div className="mt-3">
          <Button size="sm" variant="good" icon={<Check size={12} />} loading={busy} onClick={() => void execute()}>
            Execute the plan
          </Button>
        </div>
      </>
    );
  }
  return (
    <>
      <h2 className="text-[15px] font-semibold text-text">The plan is running</h2>
      <p className="mt-1.5 text-xs leading-relaxed text-muted">
        The twin switched to <span className="num text-text">{strategy ?? "the plan"}</span> and is playing at {DEMO.recoverSpeed}x. Predicted SLA breach is now{" "}
        <span className="num font-semibold text-text">{pct(liveBreach)}</span> and updates live as the shift continues with {DEMO.robot} still down.
      </p>
      <p className="mt-1.5 text-xs leading-relaxed text-muted">That is the whole loop: mirror, rehearse, decide. Where to go next:</p>
      <ul className="mt-2 flex flex-col gap-1 text-xs">
        <li>
          <Link href="/whatif" onClick={close} className="inline-flex items-center gap-1 text-accent hover:underline">
            What-If Lab <ArrowRight size={11} />
          </Link>{" "}
          <span className="text-muted">ask &quot;what if we remove two robots?&quot; without touching the live twin</span>
        </li>
        <li>
          <Link href="/console" onClick={close} className="inline-flex items-center gap-1 text-accent hover:underline">
            Console <ArrowRight size={11} />
          </Link>{" "}
          <span className="text-muted">ask &quot;why are orders slowing down?&quot; in plain English</span>
        </li>
        <li>
          <Link href="/benchmarks" onClick={close} className="inline-flex items-center gap-1 text-accent hover:underline">
            Benchmarks <ArrowRight size={11} />
          </Link>{" "}
          <span className="text-muted">the same comparison across three warehouse sizes and several seeds</span>
        </li>
      </ul>
      <div className="mt-3">
        <Button size="sm" variant="outline" onClick={close}>
          Finish
        </Button>
      </div>
    </>
  );
}

function Tour() {
  const { step, error, close, busy, known, adopt } = useGuideStore(
    useShallow((s) => ({ step: s.step, error: s.error, close: s.close, busy: s.busy, known: s.knownDecisionIds, adopt: s.adoptDecision })),
  );
  // a decision made with the regular "Ask NEXUS to decide" control moves the tour on as well
  const fresh = useDecisionStore((s) => (s.creating ? null : (s.decisions.find((d) => !known.includes(d.id))?.id ?? null)));
  useEffect(() => {
    if (step === "incident" && !busy && fresh) adopt(fresh);
  }, [step, busy, fresh, adopt]);
  const index = TOUR_STEPS.indexOf(step);
  return (
    <div className="pointer-events-auto fade-in w-[380px] max-w-[calc(100vw-90px)] rounded-lg border border-accent/40 bg-panel/95 shadow-2xl backdrop-blur" aria-live="polite">
      <div className="flex items-center gap-2 border-b border-border px-3 py-1.5">
        <Compass size={13} className="text-accent" />
        <span className="label">Guided demo</span>
        <span className="num text-[10px] text-dim">
          {index + 1} of {TOUR_STEPS.length}
        </span>
        <div className="ml-1 flex items-center gap-1" aria-hidden>
          {TOUR_STEPS.map((s, i) => (
            <span key={s} className={`h-1 w-5 rounded-full ${i <= index ? "bg-accent" : "bg-border"}`} />
          ))}
        </div>
        <Button size="xs" variant="ghost" className="ml-auto" icon={<X size={13} />} onClick={close} aria-label="Close the guided demo" />
      </div>
      <div className="px-3 py-3">
        <StepBody step={step} />
        {error && (
          <div className="mt-2 rounded border border-bad/40 bg-bad/10 px-2 py-1.5 text-[11px] leading-relaxed text-bad" role="alert">
            {error}
          </div>
        )}
      </div>
    </div>
  );
}

/** Mounted once in the shell: the welcome card on a first visit, then the floating tour card. */
export function Guide() {
  const { mode, maybeWelcome } = useGuideStore(useShallow((s) => ({ mode: s.mode, maybeWelcome: s.maybeWelcome })));
  const pathname = usePathname();
  useEffect(() => {
    if (pathname === "/") maybeWelcome();
  }, [pathname, maybeWelcome]);

  if (mode === "welcome") return <Welcome />;
  if (mode === "tour" && pathname === "/") {
    return (
      <div className="pointer-events-none absolute left-3 top-[104px] z-20">
        <Tour />
      </div>
    );
  }
  return null;
}

export function GuideButton() {
  const openWelcome = useGuideStore((s) => s.openWelcome);
  return (
    <Button size="xs" variant="primary" icon={<Compass size={12} />} onClick={openWelcome} title="What is NEXUS, and a 3-minute guided demo">
      Guide
    </Button>
  );
}
