// Indices are persisted in desk IDs. Append new teams after the original five.
import facts from "../shared/roles.json" with { type: "json" };
export const TEAMS = facts.teams.map(([id, label, name, color, rug]) => ({
  id,
  label,
  name,
  color,
  rug,
}));
export const SEAT_BLOCK = facts.seatBlock;
const teams = new Map(TEAMS.map((t, i) => [t.id, i]));
const fallback = TEAMS.findIndex((team) => team.id === "flex");
export function teamIndex(role) {
  return teams.get(role) ?? fallback;
}
export function teamFor(a) {
  return TEAMS[teamIndex(classifyRole(a))];
}
export function roleLabel(a) {
  return teamFor(a).label;
}

// Specific assignments outrank domain terms, which outrank generic verbs.
// Count a signal once so that repetition in a long title cannot dominate.
const rules = [
  ["dev", 8, /\b(?:c\+\+|c#)(?!\w)/],
  [
    "manager",
    10,
    /\b(?:orchestrat\w*|coordinat(?:e|or|ing)|project manager|producer|team lead|manage (?:the |all )?(?:sessions|agents|team)|approve and relay|sprint planning|task delegation|project planning)\b/,
  ],
  [
    "qa",
    9,
    /\b(?:qa|tester|regression|smoke tests?|test plans?|test cases?|unit tests?|integration tests?|end to end tests?|playwright|playtest\w*|bug repro\w*|fix verification|quality assurance)\b/,
  ],
  [
    "security",
    9,
    /\b(?:security|threat model\w*|vulnerabilit\w*|penetration test\w*|permissions audit|access control|hardening)\b/,
  ],
  [
    "ops",
    8,
    /\b(?:devops|ci(?: cd)?|cd pipeline|continuous integration|deploy\w*|docker\w*|kubernetes|nginx|infrastructure|terraform|hosting|linux admin\w*|release engineering|github actions|build farm|backups?)\b/,
  ],
  [
    "audio",
    8,
    /\b(?:audio|sounds?|sfx|foley|soundtrack|music|composer|voice ?over|dubbing|ambience|ambient sounds?)\b/,
  ],
  [
    "animation",
    8,
    /\b(?:animat\w*|rigg?ing|rigs?|walk cycles?|motion capture|mocap|keyframes?|retargeting|skeletal motion|idle poses?)\b/,
  ],
  [
    "tools",
    8,
    /\b(?:tools engineer|editor (?:extension|plugin|tools?)|tooling|asset pipeline|importer|exporter|automation scripts?|commandlets?|build tools?|cli tools?|blender add ?ons?|mcp server)\b/,
  ],
  [
    "writer",
    8,
    /\b(?:writers?|copywriting|write ?ups?|rewrite|proofread\w*|documentation|docs|readme|dialogue|narrative|storyline|lore|worldbuilding|translations?|locali[sz]\w*|changelog|release notes|tutorials?|screenplay|backstory)\b/,
  ],
  [
    "game",
    7,
    /\b(?:game design\w*|level design|gameplay|game mechanics|skill trees?|progression|combat balance|economy|loot tables?|player menus?|sky dial|day night cycle|encounters?|quests?|abilities|spell system|combat system|game systems?|level layout|crafting|inventory system)\b/,
  ],
  [
    "research",
    8,
    /\b(?:research\w*|literature review|feasibility|survey|find references|explore options|case study|best practices)\b/,
  ],
  [
    "art",
    7,
    /\b(?:artists?|artwork|concepts? art|pixel art|character (?:art|portraits?)|look ?sheet|art direction|moodboards?|draw(?:ing)?|illustrat\w*|paint(?:er|ing|ed)?|sprites?|tilesets?|sculpt\w*|modell?ing|3d art|hand painted|vfx|visual effects|world remaster|environment art)\b/,
  ],
  [
    "art",
    5,
    /\b(?:hair\d*|face\d*|mesh(?:es)?|cloth|capes?|outfits?|ground effects?|emblems?|textures?|materials?|scalp|character heads?|wood|foliage|palette|shading|lighting|portraits?)\b/,
  ],
  [
    "design",
    6,
    /\b(?:ui|ux|user interface|user experience|accessibility|wireframes?|mock ?ups?|layouts?|typography|branding|icons?|dashboard|menus?|visuals?|redesign|design system)\b/,
  ],
  [
    "qa",
    5,
    /\b(?:test(?:ing|s)?|validation|validat\w*|verify|verification|reproduce)\b/,
  ],
  [
    "analyst",
    6,
    /\b(?:analy[sz]\w*|analytics|benchmark\w*|telemetry|metrics|balance plan|gap check|report|performance analysis|data extraction|profiling|spreadsheets?)\b/,
  ],
  [
    "analyst",
    8,
    /^(?:review|audit|compare|check|inspect|investigate|diagnose|evaluate)\b/,
  ],
  [
    "analyst",
    3,
    /\b(?:review|audit|investigation|check|proof|balance|extraction|compare)\b/,
  ],
  [
    "dev",
    8,
    /\b(?:programming|programmer|developer|refactor\w*|debug\w*|codebase|source code|runtime|compile\w*|crash\w*|pathfinding|algorithms?|typescript|python|sql|react|database|backend|frontend|apis?|shader code|bug fix|memory leak)\b/,
  ],
  [
    "dev",
    4,
    /\b(?:build(?:ing)?|implement\w*|develop\w*|integrat\w*|fix(?:ing)?|code|coding|software|pipeline|ship|shard controlled|simulator|server|client|scripting|optim[izs]\w*|rebuild|migration|porting|patch|feature|unreal engine)\b/,
  ],
  ["design", 3, /\b(?:design\w*|polish|restyle|look and feel)\b/],
  ["writer", 3, /^(?:write|draft|summari[sz]e|document|translate)\b/],
];
export function inferRole(task) {
  const text = String(task ?? "")
    .normalize("NFKC")
    .toLowerCase()
    .replace(/[_/\\:–—-]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
  const scores = new Map();
  for (const [id, weight, re] of rules) {
    const match = text.match(re);
    if (!match) continue;
    const entry = scores.get(id) ?? { role: id, score: 0, reason: match[0] };
    entry.score += weight;
    scores.set(id, entry);
  }
  const best = [...scores.values()].sort((a, b) => b.score - a.score)[0];
  return best ?? { role: "flex", score: 0, reason: "" };
}
export function classifyRole(a) {
  return teams.has(a.role) ? a.role : inferRole(a.task).role;
}
