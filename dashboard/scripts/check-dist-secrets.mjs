import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const distDir = path.resolve(__dirname, '../dist');

const FORBIDDEN_PATTERNS = [
  { name: 'SERVICE_ROLE', regex: /SERVICE_ROLE/i },
  { name: 'GEMINI_API_KEY', regex: /GEMINI_API_KEY/i },
  { name: 'TELEGRAM_BOT_TOKEN', regex: /TELEGRAM_BOT_TOKEN/i },
  { name: 'SUPABASE_DB_PASSWORD', regex: /SUPABASE_DB_PASSWORD/i },
  { name: 'SUPABASE_SECRET_KEY', regex: /sb_secret_[A-Za-z0-9_-]+/ },
  { name: 'GOOGLE_API_KEY_LITERAL', regex: /AIza[0-9A-Za-z_-]{35}/ },
  { name: 'TELEGRAM_TOKEN_LITERAL', regex: /\b\d{8,11}:AA[0-9A-Za-z_-]{30,}\b/ },
];

function walkFiles(dir) {
  const entries = fs.readdirSync(dir, { withFileTypes: true });
  const files = [];
  for (const entry of entries) {
    const full = path.join(dir, entry.name);
    if (entry.isDirectory()) {
      files.push(...walkFiles(full));
    } else if (entry.isFile()) {
      files.push(full);
    }
  }
  return files;
}

if (!fs.existsSync(distDir)) {
  console.error(`Error: dist directory not found at ${distDir}. Run "npm run build" first.`);
  process.exit(1);
}

const files = walkFiles(distDir);
const violations = [];

for (const filePath of files) {
  const ext = path.extname(filePath).toLowerCase();
  if (!['.js', '.mjs', '.css', '.html', '.json', '.txt', '.svg'].includes(ext)) {
    continue;
  }
  const content = fs.readFileSync(filePath, 'utf8');
  for (const rule of FORBIDDEN_PATTERNS) {
    if (rule.regex.test(content)) {
      violations.push({
        file: path.relative(distDir, filePath),
        rule: rule.name,
      });
    }
  }
}

if (violations.length > 0) {
  console.error('SECURITY FAILURE: Forbidden secret patterns detected in dist/:');
  for (const v of violations) {
    console.error(`  - ${v.file}: matched ${v.rule}`);
  }
  process.exit(1);
}

console.log(`Secret scan passed: ${files.length} files scanned in dist/ with 0 forbidden patterns.`);
