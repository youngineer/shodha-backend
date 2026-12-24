// Short lines for the footer: [words, who said it]. Only ones with a known source.
const QUOTES = [
  ["Simplicity is prerequisite for reliability.", "Edsger W. Dijkstra"],
  ["What I cannot create, I do not understand.", "Richard Feynman"],
  ["The purpose of computing is insight, not numbers.", "Richard Hamming"],
  ["Controlling complexity is the essence of computer programming.", "Brian Kernighan"],
  ["The best way to predict the future is to invent it.", "Alan Kay"],
  ["Premature optimization is the root of all evil.", "Donald Knuth"],
  ["Talk is cheap. Show me the code.", "Linus Torvalds"],
  ["Chance favours only the prepared mind.", "Louis Pasteur"],
  ["Adding manpower to a late software project makes it later.", "Fred Brooks"],
  ["Fall seven times, stand up eight.", "Japanese proverb"],
  ["Little by little, the bird builds its nest.", "French proverb"],
  ["Well begun is half done.", "Greek proverb"],
  ["A journey of a thousand miles begins with a single step.", "Tao Te Ching"],
];

let last = -1;

/** Another line than the one before. */
export function nextQuote() {
  let i = Math.floor(Math.random() * (QUOTES.length - (last < 0 ? 0 : 1)));
  if (last >= 0 && i >= last) i += 1;
  last = i;
  return QUOTES[i];
}
