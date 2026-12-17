import { mkdirSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

const PROJECT_ROOT = fileURLToPath(new URL('../..', import.meta.url));

export function resolveProjectRoot() {
  return PROJECT_ROOT;
}

export function getDataPaths() {
  const cacheRoot = resolve(process.env.SHORT_ETF_CACHE_DIR || join(PROJECT_ROOT, '.cache'));
  const paths = {
    pluginRoot: PROJECT_ROOT,
    dataRoot: cacheRoot,
    legacyTeam: '',
    legacyPython: '',
    evidenceDir: join(cacheRoot, 'tool-evidence'),
    cacheDir: join(cacheRoot, 'research-cache'),
    legacyEvidenceDir: '',
  };
  mkdirSync(paths.evidenceDir, { recursive: true });
  mkdirSync(paths.cacheDir, { recursive: true });
  return paths;
}
