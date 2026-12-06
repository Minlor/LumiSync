import assert from "node:assert/strict";
import { access, readFile } from "node:fs/promises";
import test from "node:test";
import { readAppVersion, releaseLine } from "../src/app-version.mjs";

const version = readAppVersion(new URL("../../lumisync/__init__.py", import.meta.url));

test("builds the LumiSync product page as static HTML", async () => {
  const html = await readFile(new URL("../dist/index.html", import.meta.url), "utf8");

  assert.match(html, /<title>LumiSync — Screen\. Sound\. Light\. In sync\.<\/title>/i);
  assert.match(html, /Lights and plugs\./);
  assert.match(html, /optional vendor accounts for cloud control/);
  assert.ok(html.includes(`Download LumiSync ${version}.`), `download heading names ${version}`);
  assert.match(html, /without an Android app package or developer account/);
  assert.match(html, /https:\/\/github\.com\/Minlor\/LumiSync#account-setup/);
  assert.doesNotMatch(html, /docs\/vendor-accounts\.md/);
  assert.match(html, /readings refresh every five seconds/i);
  assert.match(html, /Example data\./);
  assert.match(html, /<table class="deviceTable">/);
  assert.doesNotMatch(html, /No account · No cloud required|Single-file installer/);
  assert.match(html, /Different brands\./);
  assert.match(html, /LumiSync-Setup\.exe/);
  assert.doesNotMatch(html, /LumiSync\.exe/);
  assert.match(html, /LumiSync-x86_64\.AppImage/);
  assert.ok(html.includes(`New in ${releaseLine(version)}: PC lighting`), `release note names ${releaseLine(version)}`);
  assert.match(html, /<meta name="description" content="[^"]*plus PC lighting/);
  assert.match(html, /plus PC lighting \(Gigabyte, Logitech, Lorgar, ASUS laptops\)/);
  assert.match(html, /\/images\/pc-lighting\.png/);
  assert.match(html, /https:\/\/lumisync\.minlor\.net\/og\.png/);
  assert.doesNotMatch(html, /codex-preview|chatgpt\.site|react-loading-skeleton/i);
});

test("ships the existing Cloudflare Pages target and branded assets", async () => {
  await Promise.all([
    access(new URL("../dist/404.html", import.meta.url)),
    access(new URL("../dist/favicon.svg", import.meta.url)),
    access(new URL("../dist/lumisync-mark.png", import.meta.url)),
    access(new URL("../dist/lumisync-app.png", import.meta.url)),
    access(new URL("../dist/og.png", import.meta.url)),
    access(new URL("../dist/images/devices.png", import.meta.url)),
    access(new URL("../dist/images/monitor-sync.png", import.meta.url)),
    access(new URL("../dist/images/music-sync.png", import.meta.url)),
    access(new URL("../dist/images/accounts.png", import.meta.url)),
    access(new URL("../dist/images/plug-energy.png", import.meta.url)),
    access(new URL("../dist/images/pc-lighting.png", import.meta.url)),
  ]);

  const [page, config, packageJson] = await Promise.all([
    readFile(new URL("../app/page.tsx", import.meta.url), "utf8"),
    readFile(new URL("../wrangler.jsonc", import.meta.url), "utf8"),
    readFile(new URL("../package.json", import.meta.url), "utf8"),
  ]);

  assert.match(page, /Free &amp; open source · Windows &amp; Linux/);
  assert.match(config, /"name": "lumisync"/);
  assert.match(config, /"pages_build_output_dir": "\.\/dist"/);
  assert.doesNotMatch(config, /"workers_dev"|"custom_domain"|"assets"/);
  assert.match(packageJson, /wrangler pages deploy dist --project-name=lumisync --branch=main/);
  assert.doesNotMatch(packageJson, /vinext|site-creator|react-loading-skeleton/);
});
