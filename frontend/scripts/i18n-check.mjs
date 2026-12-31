// Checks the translation files in public/i18n against English, the reference.
//
//   npm run i18n:check
//
// Reports, for each language:
//   - keys missing compared to en.json (they show in English meanwhile),
//   - keys left empty (they show in English too),
//   - keys that en.json does not have (probably a typo or a removed text),
//   - {{values}} that differ from the English text.
// Then the keys written in the code (src/app) that en.json lacks.
// Exits with 1 when something is wrong, so it can run before a commit.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const dir = path.join(root, "public", "i18n");
const REFERENCE = "en";

/** Every leaf of a translation file, as `a.b.c` → text. */
function flatten(tree, prefix = "", out = new Map()) {
  for (const [key, value] of Object.entries(tree)) {
    const name = prefix ? `${prefix}.${key}` : key;
    if (value && typeof value === "object") flatten(value, name, out);
    else out.set(name, String(value));
  }
  return out;
}

const read = (lang) =>
  flatten(JSON.parse(fs.readFileSync(path.join(dir, `${lang}.json`), "utf8")));
const params = (text) =>
  [...text.matchAll(/\{\{\s*(\w+)\s*\}\}/g)]
    .map((m) => m[1])
    .sort()
    .join(",");

const reference = read(REFERENCE);
const langs = fs
  .readdirSync(dir)
  .filter((file) => file.endsWith(".json"))
  .map((file) => file.slice(0, -5))
  .filter((lang) => lang !== REFERENCE);

let problems = 0;
const report = (title, items) => {
  if (!items.length) return;
  problems += items.length;
  console.log(`  ${title} (${items.length}):`);
  for (const item of items) console.log(`    ${item}`);
};

console.log(`${REFERENCE}.json: ${reference.size} keys (reference)`);
for (const lang of langs) {
  const texts = read(lang);
  console.log(`${lang}.json: ${texts.size} keys`);
  report(
    "missing",
    [...reference.keys()].filter((key) => !texts.has(key)),
  );
  report(
    "empty",
    [...texts].filter(([, text]) => !text.trim()).map(([key]) => key),
  );
  report(
    "not in en.json",
    [...texts.keys()].filter((key) => !reference.has(key)),
  );
  report(
    "{{values}} differ from English",
    [...texts]
      .filter(
        ([key, text]) =>
          reference.has(key) &&
          text.trim() &&
          params(text) !== params(reference.get(key)),
      )
      .map(([key, text]) => `${key}: "${text}"`),
  );
}

// Keys written as plain strings in the code: 'a.b' | transloco, t('a.b'),
// { key: 'a.b' }, labelKey: 'a.b'... Keys built at run time are not seen.
const used = new Set();
// In a template, "..." is an expression (card.pk): only '...' is a string.
const patterns = {
  ts: /['"]([a-z][a-zA-Z]*(?:\.[a-zA-Z_][a-zA-Z0-9_]*)+)['"]/g,
  html: /'([a-z][a-zA-Z]*(?:\.[a-zA-Z_][a-zA-Z0-9_]*)+)'/g,
};
const walk = (folder) => {
  for (const entry of fs.readdirSync(folder, { withFileTypes: true })) {
    const file = path.join(folder, entry.name);
    if (entry.isDirectory()) walk(file);
    else if (
      /\.(ts|html)$/.test(entry.name) &&
      !entry.name.endsWith(".spec.ts")
    ) {
      const pattern = entry.name.endsWith(".html")
        ? patterns.html
        : patterns.ts;
      for (const match of fs.readFileSync(file, "utf8").matchAll(pattern)) {
        const [first] = match[1].split(".");
        if ([...reference.keys()].some((key) => key.startsWith(`${first}.`)))
          used.add(match[1]);
      }
    }
  }
};
walk(path.join(root, "src", "app"));
console.log(`code: ${used.size} keys written in src/app`);
report(
  "used in the code but not in en.json",
  [...used].filter((key) => !reference.has(key)).sort(),
);

if (problems) {
  console.log(`\n${problems} problem(s).`);
  process.exit(1);
}
console.log("\nAll translation files match en.json.");
