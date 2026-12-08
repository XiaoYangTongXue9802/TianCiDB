#!/usr/bin/env node
// 生成源库的一致性快照与 gzip 包。只做整库备份，不筛选、不改写任何表。
// 用法：
//   node tools/make_source_snapshot.mjs \
//     --poetry ../poetry.db \
//     --annotator ../annotator.db \
//     --out source \
//     --tag source-v1

import { DatabaseSync, backup } from 'node:sqlite';
import { createHash } from 'node:crypto';
import { createReadStream, createWriteStream } from 'node:fs';
import { mkdir, stat, writeFile } from 'node:fs/promises';
import { createGzip } from 'node:zlib';
import { pipeline } from 'node:stream/promises';
import path from 'node:path';

function parseArgs(argv) {
  const out = {};
  for (let i = 0; i < argv.length; i += 1) {
    const key = argv[i];
    if (!key.startsWith('--')) throw new Error(`unexpected argument: ${key}`);
    const name = key.slice(2);
    const value = argv[i + 1];
    if (!value || value.startsWith('--')) throw new Error(`missing value for ${key}`);
    out[name] = value;
    i += 1;
  }
  return out;
}

const args = parseArgs(process.argv.slice(2));
if (!args.poetry || !args.annotator || !args.out) {
  console.error('usage: node tools/make_source_snapshot.mjs --poetry <poetry.db> --annotator <annotator.db> --out <dir> [--tag <release-tag>]');
  process.exit(1);
}

const outDir = path.resolve(args.out);
await mkdir(outDir, { recursive: true });

function sha256(file) {
  return new Promise((resolve, reject) => {
    const hash = createHash('sha256');
    createReadStream(file)
      .on('data', (chunk) => hash.update(chunk))
      .on('error', reject)
      .on('end', () => resolve(hash.digest('hex')));
  });
}

async function gzipFile(src, dest) {
  await pipeline(
    createReadStream(src),
    createGzip({ level: 6 }),
    createWriteStream(dest),
  );
}

function countsForPoetry(db) {
  const counts = {
    authors_zh_hans: db.prepare('SELECT COUNT(*) AS c FROM authors_zh_hans').get().c,
    authors_zh_hant: db.prepare('SELECT COUNT(*) AS c FROM authors_zh_hant').get().c,
    poems_zh_hans: db.prepare('SELECT COUNT(*) AS c FROM poems_zh_hans').get().c,
    poems_zh_hant: db.prepare('SELECT COUNT(*) AS c FROM poems_zh_hant').get().c,
    dynasties_zh_hans: db.prepare('SELECT COUNT(*) AS c FROM dynasties_zh_hans').get().c,
    poetry_types_zh_hans: db.prepare('SELECT COUNT(*) AS c FROM poetry_types_zh_hans').get().c,
    author_description_nonempty: db.prepare(
      "SELECT COUNT(*) AS c FROM authors_zh_hans WHERE description IS NOT NULL AND TRIM(description) <> ''",
    ).get().c,
  };
  return counts;
}

function countsForAnnotator(db) {
  const byState = db.prepare(
    'SELECT Domain, State, COUNT(*) AS c FROM Tasks GROUP BY Domain, State ORDER BY Domain, State',
  ).all();
  return {
    tasks: db.prepare('SELECT COUNT(*) AS c FROM Tasks').get().c,
    author_tasks: db.prepare("SELECT COUNT(*) AS c FROM Tasks WHERE Domain = 'author'").get().c,
    poem_tasks: db.prepare("SELECT COUNT(*) AS c FROM Tasks WHERE Domain = 'poem'").get().c,
    context_nonempty: db.prepare(
      "SELECT COUNT(*) AS c FROM Tasks WHERE ContextJson IS NOT NULL AND TRIM(ContextJson) <> ''",
    ).get().c,
    author_context_nonempty: db.prepare(
      "SELECT COUNT(*) AS c FROM Tasks WHERE Domain = 'author' AND ContextJson IS NOT NULL AND TRIM(ContextJson) <> ''",
    ).get().c,
    poem_context_nonempty: db.prepare(
      "SELECT COUNT(*) AS c FROM Tasks WHERE Domain = 'poem' AND ContextJson IS NOT NULL AND TRIM(ContextJson) <> ''",
    ).get().c,
    by_domain_state: byState.map((row) => ({ domain: row.Domain, state: row.State, count: row.c })),
  };
}

const jobs = [
  { name: 'poetry', src: path.resolve(args.poetry), counts: countsForPoetry },
  { name: 'annotator', src: path.resolve(args.annotator), counts: countsForAnnotator },
];

const manifest = {
  project: 'tianci-poetry',
  release_tag: args.tag || null,
  generated_at: new Date().toISOString(),
  note: '完整 SQLite 快照，未筛选、未改写。每个模型分支必须自行解压、核对计数并生成自己的 extraction manifest。',
  files: [],
};

const sums = [];

for (const job of jobs) {
  const sqlitePath = path.join(outDir, `${job.name}.db`);
  const gzipPath = `${sqlitePath}.gz`;

  const source = new DatabaseSync(job.src, { readOnly: true });
  await backup(source, sqlitePath);
  source.close();

  const snapshot = new DatabaseSync(sqlitePath, { readOnly: true });
  const counts = job.counts(snapshot);
  snapshot.close();

  await gzipFile(sqlitePath, gzipPath);

  const sqliteStat = await stat(sqlitePath);
  const gzipStat = await stat(gzipPath);
  const sqliteSha = await sha256(sqlitePath);
  const gzipSha = await sha256(gzipPath);

  manifest.files.push({
    name: job.name,
    sqlite: `${job.name}.db`,
    sqlite_bytes: sqliteStat.size,
    sqlite_sha256: sqliteSha,
    gzip: `${job.name}.db.gz`,
    gzip_bytes: gzipStat.size,
    gzip_sha256: gzipSha,
    counts,
  });
  sums.push(`${gzipSha}  ${job.name}.db.gz`);
  console.log(`${job.name}: ${(sqliteStat.size / 1048576).toFixed(1)}MB -> ${(gzipStat.size / 1048576).toFixed(1)}MB  ${gzipSha}`);
}

await writeFile(path.join(outDir, 'SHA256SUMS'), `${sums.join('\n')}\n`);
await writeFile(path.join(outDir, 'MANIFEST.json'), `${JSON.stringify(manifest, null, 2)}\n`);
console.log(`wrote ${path.join(outDir, 'MANIFEST.json')}`);
