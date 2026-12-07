#!/usr/bin/env node
// Check local teaching HTML and explicit learning-state cases in an offline browser.
const fs = require('node:fs');
const path = require('node:path');
const { pathToFileURL } = require('node:url');

function argumentsFor(argv) {
  const result = { file: argv[0], outDir: 'qa' };
  const names = { '--out-dir': 'outDir', '--cases': 'cases', '--module-root': 'moduleRoot', '--browser': 'browser' };
  if (!result.file || result.file.startsWith('-')) throw Error('Usage: check_courseware.cjs file.html [--out-dir qa] [--cases cases.json] [--module-root node_modules] [--browser executable]');
  for (let i = 1; i < argv.length; i += 2) {
    if (!names[argv[i]] || !argv[i + 1]) throw Error('Unknown or incomplete option.');
    result[names[argv[i]]] = argv[i + 1];
  }
  return result;
}

async function main() {
  const options = argumentsFor(process.argv.slice(2));
  const file = path.resolve(options.file), out = path.resolve(options.outDir);
  if (!fs.statSync(file).isFile()) throw Error('Input HTML does not exist.');
  const cases = options.cases ? JSON.parse(fs.readFileSync(options.cases, 'utf8').replace(/^\uFEFF/, '')) : { cases: [] };
  if (!Array.isArray(cases.cases)) throw Error('Cases file must contain a cases array.');
  let chromium;
  try {
    ({ chromium } = require(options.moduleRoot ? path.join(path.resolve(options.moduleRoot), 'playwright') : 'playwright'));
  } catch {
    throw Error('Playwright is unavailable. Use an existing installation with --module-root or install it in the task environment.');
  }
  fs.mkdirSync(out, { recursive: true });
  const report = { passed: false, checks: [], errors: [], automaticHttpRequests: [], cases: [], viewportWidths: [320, 390, 768, 1440] };
  let browser;
  function check(value, label) {
    if (!value) throw Error(label);
    report.checks.push(label);
  }
  try {
    browser = await chromium.launch({ headless: true, ...(options.browser ? { executablePath: options.browser } : {}) });
    const context = await browser.newContext({ offline: true, acceptDownloads: true, reducedMotion: 'reduce' });
    const page = await context.newPage();
    page.on('pageerror', error => report.errors.push(error.message));
    // Store origins only: query strings can contain private or signed data.
    page.on('request', request => { if (/^https?:/.test(request.url())) report.automaticHttpRequests.push(new URL(request.url()).origin); });
    const url = pathToFileURL(file).href;
    await page.goto(url);
    await page.evaluate(() => document.fonts.ready);
    const images = await page.locator('img').evaluateAll(async elements => {
      await Promise.all(elements.map(image => image.decode().catch(() => {})));
      return elements.map(image => ({ loaded: image.complete && image.naturalWidth > 0, hasAlt: image.hasAttribute('alt') }));
    });
    check(images.every(image => image.loaded), 'All image elements load offline');
    check(images.every(image => image.hasAlt), 'Image elements have alt attributes');
    for (const width of report.viewportWidths) {
      await page.setViewportSize({ width, height: 1000 });
      const overflow = await page.evaluate(() => document.documentElement.scrollWidth > innerWidth + 1);
      check(!overflow, `No page horizontal overflow at ${width}px`);
    }
    for (const [index, scenario] of cases.cases.entries()) {
      if (typeof scenario.name !== 'string' || !Array.isArray(scenario.steps)) throw Error('Each case needs name and steps.');
      await page.setViewportSize({ width: 1200, height: 1000 });
      await page.goto(url);
      const caseResult = { name: scenario.name, passed: false, steps: scenario.steps.length };
      report.cases.push(caseResult);
      for (const [stepIndex, step] of scenario.steps.entries()) {
        const locator = step.selector ? page.locator(step.selector) : null;
        const label = `${scenario.name}: ${stepIndex + 1} ${step.op}`;
        switch (step.op) {
          case 'click': await locator.click(); break;
          case 'fill': await locator.fill(String(step.value)); break;
          case 'setInput': await locator.evaluate((element, value) => { element.value = value; element.dispatchEvent(new Event('input', { bubbles: true })); element.dispatchEvent(new Event('change', { bubbles: true })); }, String(step.value)); break;
          case 'press': if (locator) await locator.press(step.key); else await page.keyboard.press(step.key); break;
          case 'reload': await page.reload(); break;
          case 'expectText': {
            const actual = await locator.innerText();
            if (step.equals === undefined && step.includes === undefined) throw Error('expectText needs equals or includes.');
            check(step.equals !== undefined ? actual === String(step.equals) : actual.includes(String(step.includes)), label);
            break;
          }
          case 'expectInputValue': check(await locator.inputValue() === String(step.equals), label); break;
          case 'expectAttribute': check(await locator.getAttribute(step.attribute) === String(step.equals), label); break;
          case 'expectCount': check(await locator.count() === step.equals, label); break;
          case 'expectVisible': await locator.waitFor({ state: 'visible' }); check(true, label); break;
          case 'expectHidden': await locator.waitFor({ state: 'hidden' }); check(true, label); break;
          case 'expectEnabled': check(await locator.isEnabled(), label); break;
          case 'expectDisabled': check(await locator.isDisabled(), label); break;
          case 'download': {
            if (!Array.isArray(step.includes)) throw Error('download needs an includes array to check actual exported content.');
            const [download] = await Promise.all([page.waitForEvent('download'), locator.click()]);
            const target = path.join(out, `export-${index + 1}-${stepIndex + 1}.txt`);
            await download.saveAs(target);
            const content = fs.readFileSync(target, 'utf8');
            check(step.includes.every(value => content.includes(String(value))), label);
            break;
          }
          default: throw Error(`Unsupported operation: ${step.op}`);
        }
      }
      caseResult.passed = true;
    }
    await page.goto(url);
    await page.locator('img').evaluateAll(elements => Promise.all(elements.map(image => image.decode().catch(() => {}))));
    for (const [name, width] of [['desktop', 1440], ['mobile', 390]]) {
      await page.setViewportSize({ width, height: 1000 });
      await page.screenshot({ path: path.join(out, name + '.png'), animations: 'disabled' });
    }
    check(!report.errors.length, 'No browser script errors');
    check(!report.automaticHttpRequests.length, 'No automatic HTTP requests during offline use');
    report.passed = true;
  } catch (error) {
    report.failure = error.message;
  } finally {
    if (browser) await browser.close();
    fs.writeFileSync(path.join(out, 'report.json'), JSON.stringify(report, null, 2));
  }
  console.log(JSON.stringify({ passed: report.passed, checks: report.checks.length, cases: report.cases, ...(report.failure ? { failure: report.failure } : {}) }));
  if (!report.passed) process.exitCode = 1;
}

main().catch(error => { console.error(error.message); process.exitCode = 1; });
