// Confirm that the QA tool catches real failures in unrelated, isolated HTML fixtures.
const fs = require('node:fs'), os = require('node:os'), path = require('node:path');
const { spawnSync } = require('node:child_process');
const root = path.resolve(__dirname, '..');
const script = path.join(root, 'skills/textbook-interactive-courseware/scripts/check_courseware.cjs');
const temp = fs.mkdtempSync(path.join(os.tmpdir(), 'courseware-browser-tests-'));
const runtimeOptions = process.argv.slice(2);
const base = `<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Local check fixture</title><style>body{margin:20px;font:18px sans-serif}button{padding:12px}</style><body><h1>证据逐步增加</h1><button id="next" disabled>补充资料</button><button id="judge">先留下判断</button><p id="evidence" hidden>补充证据</p><script>document.querySelector('#judge').onclick=()=>document.querySelector('#next').disabled=false;document.querySelector('#next').onclick=()=>document.querySelector('#evidence').hidden=false;</script></body></html>`;
const cases = { cases: [{ name: '先判断再看证据', steps: [{ op: 'expectDisabled', selector: '#next' }, { op: 'expectHidden', selector: '#evidence' }, { op: 'click', selector: '#judge' }, { op: 'click', selector: '#next' }, { op: 'expectVisible', selector: '#evidence' }] }] };
const casesPath = path.join(temp, 'cases.json');fs.writeFileSync(casesPath, JSON.stringify(cases));
const results = [];
function run(name, html, expectedPass, failurePart) {
  const file = path.join(temp, name + '.html'), out = path.join(temp, name);
  fs.writeFileSync(file, html);
  const processResult = spawnSync(process.execPath, [script, file, '--out-dir', out, '--cases', casesPath, ...runtimeOptions], { encoding: 'utf8', timeout: 30000 });
  if (processResult.error) throw processResult.error;
  const report = JSON.parse(fs.readFileSync(path.join(out, 'report.json'), 'utf8'));
  if (report.passed !== expectedPass || (failurePart && !report.failure?.includes(failurePart))) throw Error(name + ': ' + JSON.stringify(report));
  if ((processResult.status === 0) !== expectedPass) throw Error('Incorrect failure exit code: ' + name);
  results.push({ name, observed: expectedPass ? 'passes' : 'failure detected', expectedFailure: failurePart || null });
}
try {
  run('working-evidence-flow', base, true);
  run('overflow-regression', base.replace('</style>', 'body{min-width:2000px}</style>'), false, 'horizontal overflow');
  run('automatic-network-regression', base.replace('</script>', "fetch('https://example.invalid/blocked').catch(()=>{});</script>"), false, 'automatic HTTP');
  run('early-reveal-regression', base.replace('id="next" disabled', 'id="next"'), false, 'expectDisabled');
  fs.mkdirSync(path.join(__dirname, 'results'), { recursive: true });
  fs.writeFileSync(path.join(__dirname, 'results/browser-tool-tests.json'), JSON.stringify({ passed: true, tests: results }, null, 2));
  console.log(JSON.stringify({ passed: true, tests: results.length }));
} finally {
  // Only remove the exact directory created by mkdtemp inside the OS temp directory.
  if (path.dirname(temp) === os.tmpdir() && path.basename(temp).startsWith('courseware-browser-tests-')) fs.rmSync(temp, { recursive: true, force: true });
}
