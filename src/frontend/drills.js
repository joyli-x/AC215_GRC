// Targeted drills: short, single-skill practice with a model contrast (weak vs strong) and one
// measurable goal. Pure data and helpers, no DOM; the Drills page in app.js draws them.
// Prompts come from the question bank when the page has a pool of role-matched bank questions
// (POST /questions); each drill prefers bank questions tagged with the competencies in `fits`.
// The written `prompts` are only a fallback for when there is no pool yet.
// Every goal uses a measure the pipeline already returns (see logic.js metricOf), so a drill's result
// is checked exactly like an exercise from the Results page.
import { metricOf, goalText, num } from "./logic.js";

export const TRACKS = [
  {
    id: "star", name: "STAR structure", blurb: "Shape the story so the interviewer can follow it.",
    drills: [
      {
        id: "setup", fits: ["problem_solving", "change_agility", "collaboration"], title: "The 10-second setup", short: "The 10-second setup",
        summary: "Get from Situation to Task fast. Keep the setup to two or three sentences: when, what was at stake, and what you were responsible for. The interviewer wants the action, not the backstory.",
        weak: { text: "So back in 2022 we were working on this API integration with a vendor in Berlin, and their team was really slow, and my manager was away, and we had three other priorities at the time…", why: "Too much background before we learn what the problem was." },
        strong: { text: "In 2022 I led an API integration where a vendor delay put our launch date at risk. My job was to get their developers aligned and still ship on time.", why: "Timeline, problem and your responsibility in two sentences." },
        prompts: ["Describe a project where the scope grew after you had started.",
          "Tell me about a time a deadline was at risk because of someone outside your team.",
          "Tell me about a time you had to deliver with less time than you expected."],
        goal: { metric: "structure", op: ">=", target: 4 },
        tips: ["Open with when and what was at stake, in one sentence.", "Say \"My job was…\" by the second sentence.",
          "Cut names, places and side plots that don't change the outcome."],
        star: true,
      },
      {
        id: "action", fits: ["problem_solving", "stewardship", "collaboration"], title: "Action mapping: say what you did", short: "Action mapping",
        summary: "Interviewers are hiring you, not your team. In the Action part, use \"I\" for the steps you took, and name each step as a verb: decided, wrote, convinced, measured.",
        weak: { text: "We looked at the logs and we figured out it was the cache, so we changed the config and the team rolled it out.", why: "Only \"we\": it's unclear what you personally did." },
        strong: { text: "I pulled the logs for the slow requests, traced them to the cache, wrote the config change and walked the team through the rollout plan.", why: "Four concrete actions, each clearly yours." },
        prompts: ["Tell me about a time you fixed a problem nobody else had noticed.",
          "Describe a time you took the lead on something without being asked.",
          "Tell me about a technical decision you made and how you made it."],
        goal: { metric: "individual_contribution", op: ">=", target: 4 },
        tips: ["Count your \"I\" sentences in the Action part: aim for three or more.", "Use \"we\" for context, \"I\" for the steps.",
          "One verb per step: decided, built, convinced, measured."],
        star: true,
      },
      {
        id: "outcome", fits: ["continuous_improvement", "service_focus", "problem_solving"], title: "Quantify the outcome", short: "Quantifying outcomes",
        summary: "End with a result someone could check: a number, a before and after, or a concrete consequence. \"It went well\" gives the interviewer nothing to remember.",
        weak: { text: "In the end it went really well and everyone was happy with it.", why: "No result anyone could check." },
        strong: { text: "We launched two days early, page load dropped from 4 seconds to 1.2, and support tickets about checkout fell by about a third.", why: "Three measurable results, with before and after." },
        prompts: ["Tell me about the project you're proudest of.",
          "Describe a time you improved a process.",
          "Tell me about a time you used data to change someone's mind."],
        goal: { metric: "specificity", op: ">=", target: 4 },
        tips: ["Give one number, even an estimate (\"about a third\").", "Before → after beats a single number.",
          "If there's no number, name the concrete consequence: who used it, what changed."],
        star: true,
      },
      {
        id: "reflection", fits: ["continuous_learning", "change_agility", "continuous_improvement"], title: "Close with what you learned", short: "Closing with reflection",
        summary: "Finish with one sentence on what you'd keep or change next time. It shows judgment and gives the interviewer an easy follow-up.",
        weak: { text: "…and that was the project. Yeah.", why: "The answer just stops." },
        strong: { text: "Next time I'd bring the vendor into planning in week one; since then I've done that on every integration.", why: "A specific lesson, and proof you applied it." },
        prompts: ["Tell me about a mistake you made at work.",
          "Describe a project that didn't go as planned.",
          "Tell me about feedback that changed how you work."],
        goal: { metric: "reflection", op: ">=", target: 4 },
        tips: ["End on \"Next time I'd…\" or \"Since then I…\".", "Make the lesson specific to this story, not a general truth.",
          "Keep it to one or two sentences."],
        star: true,
      },
    ],
  },
  {
    id: "delivery", name: "Delivery", blurb: "Sound clear and confident.",
    drills: [
      {
        id: "fillers", fits: ["communication"], title: "Filler phrase pruning", short: "Filler phrase pruning",
        summary: "Replace \"um\", \"uh\" and \"like\" with a short silent pause. A pause sounds like thinking; a filler sounds like hesitation.",
        weak: { text: "So, um, the main thing was, like, we had, uh, a lot of, um, tickets coming in.", why: "Four fillers in one sentence." },
        strong: { text: "The main problem was volume. [pause] We had three times the usual tickets coming in.", why: "Same content, a pause instead of fillers." },
        prompts: ["Walk me through your résumé.", "Why do you want this role?", "Tell me about a time you had to learn something quickly."],
        goal: { metric: "filler_count", op: "<", target: 3 },
        tips: ["When you feel an \"um\" coming, close your mouth and pause.", "Slow your first sentence down; fillers cluster at the start.",
          "Know your first line by heart so you don't need a run-up."],
      },
      {
        id: "length", fits: ["problem_solving", "collaboration"], title: "The two-minute answer", short: "The two-minute answer",
        summary: "Give the short version first; the interviewer will ask for more. Aim to finish the whole STAR story in under two minutes.",
        weak: { text: "A four-minute answer that covers three projects and the history of the team.", why: "The point gets lost; the interviewer has to interrupt." },
        strong: { text: "One project, one problem, three actions, one result, about 90 seconds.", why: "Leaves time for follow-up questions." },
        prompts: ["Tell me about yourself.", "Tell me about a challenging project.", "Describe a time you led a team."],
        goal: { metric: "duration_s", op: "<=", target: 120 },
        tips: ["Pick one story, not two.", "Spend about 20% on Situation and Task, 60% on Action, 20% on Result.",
          "Stop after the result; let them ask."],
      },
      {
        id: "pace", fits: ["communication", "continuous_learning"], title: "Steady pace", short: "Steady pace",
        summary: "120–160 words per minute is easy to follow. Nerves push most people faster; aim for the middle of the range.",
        weak: { text: "Rushing through the story at 190 words per minute.", why: "Hard to follow, sounds nervous." },
        strong: { text: "Around 140 words per minute, slowing down for the result.", why: "Easy to follow, and the key point lands." },
        prompts: ["Describe a complex project to someone outside your field.", "Tell me about a time you disagreed with your manager.",
          "What is a technical concept you could teach me in two minutes?"],
        goal: { metric: "speaking_rate_wpm", op: "between", target: [120, 160] },
        tips: ["Breathe at every full stop.", "Slow down on numbers and names.", "Practice the first 15 seconds at a deliberately calm pace."],
      },
    ],
  },
  {
    id: "presence", name: "Presence", blurb: "Eye contact on camera.",
    drills: [
      {
        id: "camera", fits: ["communication", "collaboration"], title: "Talk to the lens", short: "Talk to the lens",
        summary: "On video, eye contact means looking at the camera, not at the interviewer's face on screen. Look at the lens for most of the answer, especially when you make your main point.",
        weak: { text: "Looking at your own preview or your notes for most of the answer.", why: "Reads as avoiding eye contact." },
        strong: { text: "Looking at the lens, glancing away briefly to think, then coming back.", why: "Natural, and reads as confident." },
        prompts: ["Tell me about a time you persuaded someone.", "What are you looking for in your next role?", "Tell me about a time you received difficult feedback."],
        goal: { metric: "gaze_on_camera", op: ">=", target: 0.6 },
        tips: ["Put a sticker or arrow next to the lens.", "Move the video window right under the camera.", "Glancing away to think is fine; come back for the main point."],
      },
      {
        id: "lookaway", fits: ["collaboration", "service_focus"], title: "Come back to the camera", short: "Come back to the camera",
        summary: "Short glances away are natural. Long ones (6 seconds or more) read as reading notes. Keep every look-away under 4 seconds.",
        weak: { text: "Reading a bullet list off to the side for ten seconds.", why: "Looks like reading, not answering." },
        strong: { text: "A two-second glance to recall a number, then back to the lens.", why: "Thinking is visible but short." },
        prompts: ["Walk me through a project on your résumé.", "Tell me about a time you had to prioritise.", "Why are you leaving your current role?"],
        goal: { metric: "lookaway_s", op: "<=", target: 4 },
        tips: ["Don't keep notes open while answering.", "If you need to think, look down briefly, then come back.", "Land your result while looking at the lens."],
      },
    ],
  },
];

export const ALL_DRILLS = TRACKS.flatMap((t) => t.drills.map((d, i) => ({ ...d, track: t.id, trackName: t.name, n: i + 1, of: t.drills.length })));
export const drillById = (id) => ALL_DRILLS.find((d) => d.id === id) || null;

// The drill after this one in the same track, or null at the end.
export function nextDrill(id) {
  const d = drillById(id);
  if (!d) return null;
  const t = TRACKS.find((x) => x.id === d.track);
  const i = t.drills.findIndex((x) => x.id === id);
  return i + 1 < t.drills.length ? drillById(t.drills[i + 1].id) : null;
}

// The prompts for a drill: bank questions from `pool` that fit the drill's competencies, then the
// other behavioral bank questions, then the written fallback prompts. Each is {question_id, question_text, …}.
export function drillPrompts(drill, pool = []) {
  const bank = (pool || []).filter((q) => q && q.question_id && q.question_text);
  const fit = (q) => (q.competencies || []).filter((c) => drill.fits.includes(c)).length;
  const kind = (q) => (q.question_type === "behavioral" || q.question_type === "situational" ? 1 : 0);
  const ranked = bank.map((q, i) => ({ q, i, f: fit(q), k: kind(q) }))
    .sort((a, b) => b.f - a.f || b.k - a.k || a.i - b.i).map((x) => ({ ...x.q, from_bank: true }));
  const own = drill.prompts.map((t) => ({ question_id: "", question_text: t, from_bank: false }));
  return ranked.length ? ranked.concat(own) : own;
}

// A drill in the shape the follow-up page and goal checks use (the same as logic.js fromFollowup).
// `last` is the measured value from the previous attempt at this drill, if any.
export function drillExercise(drill, promptIndex = 0, last = null, pool = []) {
  const metric = metricOf(drill.goal);
  const dim = metric.key.startsWith("score:") ? metric.key.slice(6) : null;
  const baseline = num(last);
  const prompts = drillPrompts(drill, pool);
  const prompt = prompts[((promptIndex % prompts.length) + prompts.length) % prompts.length];
  const question = { question_id: prompt.question_id, question_text: prompt.question_text };
  if (prompt.source_url) question.source_url = prompt.source_url;
  return {
    item: null, metric, dim, drill: drill.id,
    kind: "Drill · " + drill.trackName,
    title: drill.title,
    text: drill.summary,
    optional: false,
    goalText: goalText(drill.goal) + (baseline !== null ? " (last time " + metric.f(baseline) + ")" : ""),
    goal: { ...drill.goal, area: dim || drill.goal.metric, baseline },
    tips: drill.tips,
    star: !!drill.star,
    question, followup: null, fromBank: prompt.from_bank,
    cta: "Record drill answer",
  };
}

// Which drills fit an answer's weak spots: metric keys (from logic.js metricOf) mapped to drill ids.
const FOR_METRIC = {
  "score:structure": "setup", "score:concision": "setup", "score:individual_contribution": "action",
  "score:specificity": "outcome", "score:evidence": "outcome", "score:reflection": "reflection",
  filler_count: "fillers", fillers_per_min: "fillers", duration_s: "length", speaking_rate_wpm: "pace",
  gaze_on_camera: "camera", lookaway: "lookaway",
};
export const drillForMetric = (key) => (key && FOR_METRIC[key] ? drillById(FOR_METRIC[key]) : null);
