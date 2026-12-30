import {readFileSync} from 'node:fs';
import {resolve} from 'node:path';
import {pathToFileURL} from 'node:url';

const [source, name] = process.argv.slice(2);
const mod = await import(pathToFileURL(resolve(source)).href);
const arg = JSON.parse(readFileSync(0, 'utf8'));
const fn = mod[name] ?? mod.default?.[name];
const result = await fn(...arg);
process.stdout.write(JSON.stringify(result, (key, value) => {
  if (typeof value === 'number' && !Number.isFinite(value)) throw Error('non-finite result');
  if (typeof value === 'undefined' || typeof value === 'function' || typeof value === 'symbol')
    throw Error('expected JSON result');
  return value;
}));
