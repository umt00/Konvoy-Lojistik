// Ön yüzün çağırdığı her API adresi sözleşmede (docs/api/openapi.json) var mı?
// Tarayıcı testleri API'yi taklit eder; yanlış adres orada görünmez. Bu kontrol onu yakalar.
// Kullanım: npm run check:api   (hata varsa çıkış kodu 1)
import { readFileSync, readdirSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { fileURLToPath } from "node:url";

const root = fileURLToPath(new URL("..", import.meta.url));
const spec = JSON.parse(readFileSync(join(root, "../docs/api/openapi.json"), "utf8"));
const paths = Object.keys(spec.paths).map(path => path.replace(/^\/api\/v1/, ""));
// Parça parça karşılaştırma: `{...}` (sözleşmede) ve `${...}` (kodda) her parçayla eşleşir.
const segments = path => path.split("/").slice(1);
const isParam = segment => /^\{[^}]*\}$/.test(segment);
function matches(code, candidate, prefix) {
  const a = segments(code), b = segments(candidate);
  if (prefix ? a.length > b.length : a.length !== b.length) return false;
  return a.every((segment, i) => segment === b[i] || isParam(segment) || isParam(b[i]) || (prefix && i === a.length - 1 && segment === ""));
}

function files(dir) {
  return readdirSync(dir).flatMap(name => {
    const full = join(dir, name);
    if (statSync(full).isDirectory()) return files(full);
    return /\.(ts|tsx)$/.test(name) && !name.endsWith(".d.ts") ? [full] : [];
  });
}

// api<...>("/yol", ...) ya da api<...>(`/yol/${id}`, ...) ya da api<...>("/yol/" + id ...)
const call = /\bapi(?:<[^()]*?>)?\(\s*(["`])(\/[^"`]*)\1\s*([+,)])/g;
const problems = [];
let checked = 0;
for (const file of files(join(root, "src"))) {
  const text = readFileSync(file, "utf8");
  for (const match of text.matchAll(call)) {
    const [, , raw, next] = match;
    const path = raw.split("?")[0].replace(/\$\{[^}]+\}/g, "{x}");
    const concatenated = next === "+";
    const ok = paths.some(candidate => matches(path, candidate, concatenated));
    checked += 1;
    if (!ok) {
      const line = text.slice(0, match.index).split("\n").length;
      problems.push(`${relative(root, file)}:${line}  ${raw}`);
    }
  }
}
if (problems.length) {
  console.error(`Sözleşmede olmayan API adresi (${problems.length}):\n  ` + problems.join("\n  "));
  process.exit(1);
}
console.log(`API adresleri sözleşmeyle uyumlu (${checked} çağrı).`);
