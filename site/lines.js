// Words for the two typewriters. Footer lines have no quotation marks, no names and no first person,
// and stay under 40 characters so that they fit on a phone.
export const NAME = "Kartik";
const CHEERS = ["King", "Champ", "Legend", "Boss", "Ace", "Pro"];
// The name comes back after every second cheer.
export const GREETINGS = CHEERS.flatMap((word, i) => (i % 2 ? [word] : [NAME, word]));

const LINES = [
  "Consistency compounds every day.",
  "Ship clean work, keep moving.",
  "Small wins build serious momentum.",
  "Focus on signal, ignore the noise.",
  "Start before it feels ready.",
  "Read the spec, then beat it.",
  "Meet timing, then add margin.",
  "Send the application today.",
  "Simple designs survive.",
  "Measure first, optimise second.",
  "Do the hard part first.",
  "Practice until it looks easy.",
  "One strong application beats ten.",
  "Ask better questions.",
  "Finish what is already open.",
  "Build proof, then show it.",
  "Slow is smooth, smooth is fast.",
  "Fix the root cause.",
  "Learn one new thing before lunch.",
  "Rest, reset, go again.",
  "Aim higher than comfortable.",
  "Let the work speak first.",
  "Keep the streak alive.",
  "Test it like it will break.",
];

let last = -1;

/** A random line, never the same one twice in a row. */
export function nextLine() {
  let i = Math.floor(Math.random() * (LINES.length - (last < 0 ? 0 : 1)));
  if (last >= 0 && i >= last) i += 1;
  last = i;
  return LINES[i];
}
