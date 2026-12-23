import assert from "node:assert/strict";
import { access, readFile } from "node:fs/promises";
import test from "node:test";
import { readAppVersion, releaseLine } from "../src/app-version.mjs";

const version = readAppVersion(new URL("../../lumisync/__init__.py", import.meta.url));

test("builds the LumiSync product page as static HTML", async () => {
  const html = await readFile(new URL("../dist/index.html", import.meta.url), "utf8");

  assert.match(html, /<title>LumiSync – Sync Govee, Tuya and PC lighting with screen and music<\/title>/);
  assert.match(html, /<meta property="og:title" content="LumiSync — Screen\. Sound\. Light\. In sync\.">/);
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
  assert.doesNotMatch(html, /LumiSync\.exe/);
  assert.match(html, /<meta name="description" content="[^"]*plus PC lighting/);
  assert.match(html, /plus PC lighting \(Gigabyte, Logitech, Lorgar, ASUS laptops\)/);
  assert.match(html, /\/images\/pc-lighting\.png/);
  assert.match(html, /https:\/\/lumisync\.minlor\.net\/og\.jpg/);
  assert.doesNotMatch(html, /codex-preview|chatgpt\.site|react-loading-skeleton/i);
});

test("links release highlights and platform downloads to the latest release", async () => {
  const html = await readDist("index.html");
  const latest = "https://github.com/Minlor/LumiSync/releases/latest";
  const headline = `<a href="${latest}">New in ${releaseLine(version)} — Custom music palettes`;
  assert.ok(html.includes(headline), "release announcement links to the current release notes");
  for (const asset of ["LumiSync-Setup.exe", "LumiSync-x86_64.AppImage"]) {
    assert.ok(html.includes(`href="${latest}/download/${asset}"`), `links to ${asset}`);
  }
  assert.match(html, /experimental on Wayland/);
  assert.match(html, /macOS screen capture is experimental and unverified/);
  assert.match(html, /no prebuilt Mac app/);
});

test("explains the new music palettes, LED layout and Govee sync options", async () => {
  const html = await readDist("index.html");
  assert.match(html, /Custom Palette[^<]*bass, mids and treble/);
  assert.match(html, /Single Colour/);
  assert.match(html, /Band Split/);
  assert.match(html, /zone keeps its test colour/);
  assert.match(html, /Govee H7020[^<]*one colour[^<]*experimental per-bulb mode/);
  assert.match(html, /Sync help/);
  assert.match(html, /Boost colour/);
});

test("ships the existing Cloudflare Pages target and branded assets", async () => {
  await Promise.all([
    access(new URL("../dist/404.html", import.meta.url)),
    access(new URL("../dist/favicon.svg", import.meta.url)),
    access(new URL("../dist/lumisync-mark.png", import.meta.url)),
    access(new URL("../dist/lumisync-app.png", import.meta.url)),
    access(new URL("../dist/og.jpg", import.meta.url)),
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

const dist = (path) => new URL(`../dist/${path.replace(/^\//, "")}`, import.meta.url);
const readDist = (path) => readFile(dist(path), "utf8");

function attribute(tag, name) {
  return new RegExp(`${name}="([^"]*)"`).exec(tag)?.[1];
}

/** The content of `<meta property|name="key">`. */
function metaContent(html, key) {
  const tag = html.match(new RegExp(`<meta (?:property|name)="${key}"[^>]*>`))?.[0];
  return tag && attribute(tag, "content");
}

/** Width and height read from a PNG or JPEG header. */
function imageSize(bytes) {
  if (bytes.readUInt32BE(0) === 0x89504e47) {
    return { width: bytes.readUInt32BE(16), height: bytes.readUInt32BE(20) };
  }
  assert.equal(bytes.readUInt16BE(0), 0xffd8, "image is PNG or JPEG");
  let offset = 2;
  while (offset < bytes.length) {
    const marker = bytes.readUInt16BE(offset);
    const length = bytes.readUInt16BE(offset + 2);
    // SOF0-SOF15 carry the frame size, except DHT (C4), JPG (C8) and DAC (CC).
    if (marker >= 0xffc0 && marker <= 0xffcf && ![0xffc4, 0xffc8, 0xffcc].includes(marker)) {
      return { width: bytes.readUInt16BE(offset + 7), height: bytes.readUInt16BE(offset + 5) };
    }
    offset += 2 + length;
  }
  throw new Error("No JPEG frame header found");
}

function structuredData(html) {
  const json = html.match(/<script type="application\/ld\+json">([\s\S]*?)<\/script>/)?.[1];
  assert.ok(json, "page has JSON-LD");
  return JSON.parse(json);
}

test("describes the page for search engines and social previews", async () => {
  const html = await readDist("index.html");

  assert.equal(metaContent(html, "viewport"), "width=device-width, initial-scale=1");
  assert.equal(metaContent(html, "theme-color"), "#11121a");
  assert.equal(metaContent(html, "color-scheme"), "dark");
  assert.equal(metaContent(html, "og:locale"), "en_US");
  assert.ok(metaContent(html, "og:image:alt"), "og:image has alt text");
  assert.ok(metaContent(html, "twitter:image:alt"), "twitter:image has alt text");
  assert.match(html, /<link rel="manifest" href="\/site\.webmanifest">/);
  assert.match(html, /<link rel="apple-touch-icon" href="\/apple-touch-icon\.png">/);
  assert.match(html, /<link rel="icon" href="\/favicon\.ico" sizes="32x32">/);
  assert.ok(html.indexOf('href="/favicon.ico"') < html.indexOf('href="/favicon.svg"'), "SVG icon is listed after the .ico");
  assert.doesNotMatch(html, /<meta name="keywords"/);

  const image = new URL(metaContent(html, "og:image"));
  assert.equal(image.origin, "https://lumisync.minlor.net");
  const size = imageSize(await readFile(dist(image.pathname)));
  assert.equal(Number(metaContent(html, "og:image:width")), size.width);
  assert.equal(Number(metaContent(html, "og:image:height")), size.height);
  assert.equal(metaContent(html, "og:image:type"), image.pathname.endsWith(".jpg") ? "image/jpeg" : "image/png");
});

test("publishes WebSite, publisher and SoftwareApplication structured data", async () => {
  const html = await readDist("index.html");
  const graph = structuredData(html)["@graph"];
  const byType = Object.fromEntries(graph.map((node) => [node["@type"], node]));

  assert.deepEqual(Object.keys(byType).sort(), ["Person", "SoftwareApplication", "WebSite"]);
  assert.equal(byType.WebSite.url, "https://lumisync.minlor.net/");
  assert.equal(byType.WebSite.publisher["@id"], byType.Person["@id"]);
  assert.ok(!byType.Person.sameAs.includes("https://github.com/Minlor/LumiSync"));
  assert.ok(byType.Person.sameAs.includes("https://github.com/Minlor"));

  const app = byType.SoftwareApplication;
  assert.equal(app.softwareVersion, version);
  assert.equal(app.name, "LumiSync");
  assert.equal(app.operatingSystem, "Windows, Linux");
  assert.equal(app.url, "https://lumisync.minlor.net/");
  assert.deepEqual(app.sameAs, ["https://github.com/Minlor/LumiSync"]);
  assert.equal(app.downloadUrl, "https://github.com/Minlor/LumiSync/releases/latest");
  assert.equal(app.installUrl, "https://github.com/Minlor/LumiSync/releases/latest");
  assert.equal(app.image, metaContent(html, "og:image"));
  assert.equal(app.description, metaContent(html, "description"));
  assert.deepEqual(app.offers, { "@type": "Offer", price: "0", priceCurrency: "USD" });
  assert.equal(app.aggregateRating, undefined);
});

test("gives each main section a stable id, a heading and a nav link", async () => {
  const html = await readDist("index.html");

  for (const id of ["features", "screen-sync", "music-sync", "pc-lighting", "devices", "download"]) {
    const section = html.match(new RegExp(`<section[^>]*id="${id}"[^>]*>([\\s\\S]*?)</section>`))?.[1];
    assert.ok(section, `section #${id} exists`);
    assert.match(section, /<h2>/, `section #${id} has a heading`);
  }
  const nav = html.match(/<nav[^>]*>([\s\S]*?)<\/nav>/)[1];
  for (const [href, text] of [["#features", "Features"], ["#devices", "Devices"], ["#download", "Download"], ["https://github.com/Minlor/LumiSync", "GitHub"]]) {
    assert.match(nav, new RegExp(`<a[^>]*href="${href}"[^>]*>(?:<svg[\\s\\S]*?</svg>\\s*)?${text}</a>`), `nav links ${text}`);
  }
  const download = html.match(/<section[^>]*id="download"[^>]*>([\s\S]*?)<\/section>/)[1];
  assert.match(download, /<a href="https:\/\/github\.com\/Minlor\/LumiSync\/releases\/latest">Release notes<\/a>/);
});

test("sizes every screenshot and only lazy-loads below the fold", async () => {
  const html = await readDist("index.html");
  const screenshots = html.match(/<img src="\/images\/[^"]+"[^>]*>/g);
  assert.ok(screenshots.length >= 6);

  for (const tag of screenshots) {
    const size = imageSize(await readFile(dist(attribute(tag, "src"))));
    assert.equal(Number(attribute(tag, "width")), size.width, `${tag} width`);
    assert.equal(Number(attribute(tag, "height")), size.height, `${tag} height`);
  }
  const hero = html.match(/<section class="hero"[\s\S]*?<\/section>/)[0].match(/<img src="\/images\/[^>]*>/)[0];
  assert.doesNotMatch(hero, /loading="lazy"/);
  for (const tag of screenshots.filter((tag) => tag !== hero)) assert.match(tag, /loading="lazy"/);
});

test("ships icons, manifest, robots.txt and sitemap.xml", async () => {
  const html = await readDist("index.html");
  const head = html.match(/<head>([\s\S]*?)<\/head>/)[1];
  const iconPaths = [...head.matchAll(/<link rel="(?:icon|apple-touch-icon|manifest)"[^>]*href="([^"]+)"/g)].map((match) => match[1]);
  assert.ok(iconPaths.includes("/favicon.ico"));

  const manifest = JSON.parse(await readDist("site.webmanifest"));
  assert.equal(manifest.name, "LumiSync");
  assert.equal(manifest.start_url, "/");
  assert.equal(manifest.theme_color, metaContent(html, "theme-color"));
  for (const icon of manifest.icons) {
    const size = imageSize(await readFile(dist(icon.src)));
    assert.equal(icon.sizes, `${size.width}x${size.height}`, `${icon.src} size`);
  }

  await Promise.all([...iconPaths, ...manifest.icons.map((icon) => icon.src)].map((path) => access(dist(path))));
  assert.deepEqual(imageSize(await readFile(dist("apple-touch-icon.png"))), { width: 180, height: 180 });

  const ico = await readFile(dist("favicon.ico"));
  assert.equal(ico.readUInt16LE(2), 1, "favicon.ico is an icon file");
  const icoSizes = Array.from({ length: ico.readUInt16LE(4) }, (_, index) => ico[6 + index * 16] || 256);
  for (const size of [16, 32, 48]) assert.ok(icoSizes.includes(size), `favicon.ico has ${size}px`);

  const robots = await readDist("robots.txt");
  assert.match(robots, /^User-agent: \*$/m);
  assert.match(robots, /^Sitemap: https:\/\/lumisync\.minlor\.net\/sitemap\.xml$/m);

  const sitemap = await readDist("sitemap.xml");
  assert.match(sitemap, /<loc>https:\/\/lumisync\.minlor\.net\/<\/loc>/);
  assert.match(sitemap, /<lastmod>\d{4}-\d{2}-\d{2}<\/lastmod>/);

  const notFound = await readDist("404.html");
  assert.match(notFound, /<meta name="robots" content="noindex" \/>/);
  assert.match(notFound, /<link rel="icon" href="\/favicon\.ico"/);
});
