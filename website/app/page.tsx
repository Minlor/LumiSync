import * as lucideIcons from "lucide-react";
import { FaGithub, FaLinux, FaPython, FaWindows } from "react-icons/fa";
import { releaseLine } from "../src/app-version.mjs";

const lucideSource = (lucideIcons as typeof lucideIcons & { default?: typeof lucideIcons }).default ?? lucideIcons;
const { ArrowDownToLine, ArrowRight, Monitor, Music2, SlidersHorizontal } = lucideSource;

const downloads = {
  windows: "https://github.com/Minlor/LumiSync/releases/latest/download/LumiSync-Setup.exe",
  linux: "https://github.com/Minlor/LumiSync/releases/latest/download/LumiSync-x86_64.AppImage",
  pypi: "https://pypi.org/project/lumisync/",
};

const accountGuide = "https://github.com/Minlor/LumiSync#account-setup";
const releaseNotes = "https://github.com/Minlor/LumiSync/releases/latest";

// Pixel sizes of the files in public/images, so the browser reserves the space
// before each screenshot loads.
const screenshotSizes = {
  "accounts": [860, 700],
  "devices": [1297, 792],
  "monitor-sync": [1297, 792],
  "music-sync": [1297, 864],
  "pc-lighting": [1180, 792],
  "plug-energy": [1297, 920],
} as const;

type ScreenshotName = keyof typeof screenshotSizes;

function Screenshot({ name, alt, caption, eager = false }: { name: ScreenshotName; alt: string; caption: string; eager?: boolean }) {
  const [width, height] = screenshotSizes[name];
  return <figure className="screenshot">
    <a href={`/images/${name}.png`} aria-label={`Open full-size screenshot: ${alt}`}>
      <img src={`/images/${name}.png`} alt={alt} width={width} height={height} loading={eager ? undefined : "lazy"} fetchPriority={eager ? "high" : undefined} />
    </a>
    <figcaption>{caption} Example data.</figcaption>
  </figure>;
}

const features = [
  { title: "Match your screen", copy: "Mirror the colours at the edge of your display across a single light or an entire room.", icon: Monitor },
  { title: "React to music", copy: "Pick a colour for each part of the music or let Auto Director choose how your lights react.", icon: Music2 },
  { title: "Control lights and plugs", copy: "Preview a brighter shade with Boost colour on supported RGB lights. Check power use on compatible smart plugs.", icon: SlidersHorizontal },
];

const devices = [
  ["Govee", "LAN / account / API", "Strips, bulbs and string lights"],
  ["iDotMatrix", "Bluetooth LE", "Pixel displays"],
  ["LSC / Tuya", "LAN / account", "Lights, switches and plugs"],
  ["PC lighting", "USB / ASUS ACPI", "Gigabyte RGB Fusion 2 boards, Logitech G502 HERO, Lorgar AZAR, ASUS TUF Gaming A15 keyboard"],
];

export default function Home({ version }: { version: string }) {
  return (
    <main>
      <nav className="nav" aria-label="Main navigation">
        <a className="brand" href="#top" aria-label="LumiSync home">
          <img src="/lumisync-mark.png" alt="" />
          <span>LumiSync</span>
        </a>
        <div className="navLinks">
          <a href="#features">Features</a>
          <a href="#devices">Devices</a>
          <a href="https://github.com/Minlor/LumiSync" target="_blank" rel="noreferrer"><FaGithub aria-hidden="true" /> GitHub</a>
          <a className="navDownload" href="#download">Download</a>
        </div>
      </nav>

      <section className="hero" id="top">
        <div className="heroCopy">
          <h1>Lights and plugs.<br />One desktop app.</h1>
          <p className="heroLead">Control Govee, Tuya and LSC devices, plus PC lighting (Gigabyte, Logitech, Lorgar, ASUS laptops), from your desktop. Sync local lights with your screen or music, draw on iDotMatrix panels, and check supported plugs&apos; energy use.</p>
          <div className="heroActions">
            <a className="button primary" href={downloads.windows}><FaWindows aria-hidden="true" /> Download for Windows <ArrowDownToLine aria-hidden="true" /></a>
            <a className="button secondary" href={downloads.linux}><FaLinux aria-hidden="true" /> Download for Linux</a>
          </div>
          <p className="heroNote">Free &amp; open source · Windows &amp; Linux. Local sync, with optional vendor accounts for cloud control.</p>
          <p className="releaseNote"><a href={releaseNotes}>{`New in ${releaseLine(version)} — Custom music palettes, clearer LED layout tests and more Govee sync options.`}</a></p>
        </div>
        <div className="heroPreview">
          <Screenshot name="plug-energy" alt="LumiSync device inventory and smart plug readings" caption="Device controls and supported plug readings." eager />
        </div>
      </section>

      <section className="featureSection" id="features">
        <div className="sectionHeading">
          <h2>Sync, control and<br />check your devices.</h2>
        </div>
        <div className="featureGrid">
          {features.map(({ title, copy, icon: Icon }) => (
            <article className="featureCard" key={title}>
              <span className="featureIcon"><Icon size={25} aria-hidden="true" /></span>
              <h3>{title}</h3>
              <p>{copy}</p>
            </article>
          ))}
        </div>
      </section>

      <section className="productSection" id="screen-sync">
        <div className="productCopy">
          <h2>Screen colours<br />across your lights.</h2>
          <p>Choose a display and drag each LED zone to match your setup. Each zone keeps its test colour as you move it, so you can follow it on the strip.</p>
          <ul>
            <li>Saved layouts that keep your zone order</li>
            <li>Adjustable capture depth and smoothing</li>
            <li>Groups and individual lights</li>
          </ul>
        </div>
        <Screenshot name="monitor-sync" alt="LumiSync monitor sync settings" caption="Map screen regions to compatible local lights." />
      </section>

      <section className="productSection productReverse" id="music-sync">
        <div className="productCopy">
          <h2>Let every beat<br />set the mood.</h2>
          <p>Use Custom Palette to pick separate colours for bass, mids and treble. With Single Colour, one shade pulses to the music.</p>
          <ul>
            <li>Band Split for separate sections of a strip</li>
            <li>Saved colours and preset palettes</li>
            <li>Automatic reactions with Auto Director</li>
          </ul>
        </div>
        <Screenshot name="music-sync" alt="LumiSync Music Sync with Band Split and a Custom Palette" caption="Choose a colour for each frequency band." />
      </section>

      <section className="productSection" id="pc-lighting">
        <div className="productCopy">
          <h2>Lighting inside<br />your PC.</h2>
          <p>The PC page lists the lighting LumiSync finds in this computer: Gigabyte RGB Fusion 2 motherboards, the Logitech G502 HERO mouse, the Lorgar AZAR keyboard and the ASUS TUF Gaming A15 laptop keyboard. No vendor software is needed.</p>
          <ul>
            <li>Found without a network search</li>
            <li>Power, brightness and colour</li>
            <li>Monitor and Music Sync targets</li>
          </ul>
        </div>
        <Screenshot name="pc-lighting" alt="PC page with example motherboard, mouse and keyboard lighting cards" caption="Lighting inside or attached to this PC." />
      </section>

      <section className="deviceSection" id="devices">
        <div className="sectionHeading compactHeading">
          <h2>Different brands.<br />One control room.</h2>
          <p>Screen and music sync use supported local connections. For setup tips specific to your light, open Sync help in Device details. You can also control devices manually through a vendor account.</p>
        </div>
        <div className="deviceContent">
          <Screenshot name="devices" alt="Example LED strip, matrix, wall switch and smart plugs" caption="Distinct device types and controls that fit their capabilities." />
          <div>
            <table className="deviceTable">
              <caption>Supported device families</caption>
              <thead><tr><th scope="col">Family</th><th scope="col">Connection</th><th scope="col">Products</th></tr></thead>
              <tbody>{devices.map(([family, connection, products]) => (
                <tr key={family}><th scope="row">{family}</th><td>{connection}</td><td>{products}</td></tr>
              ))}</tbody>
            </table>
            <p className="supportNote">Govee H7020 string lights sync in one colour over LAN by default. Try the experimental per-bulb mode for separate colours.</p>
            <p className="supportNote">Support varies by model and firmware. Local Tuya connections need an authorized device key.</p>
          </div>
        </div>
      </section>

      <section className="productSection" id="accounts">
        <div className="productCopy">
          <h2>Use the accounts<br />you already have.</h2>
          <p>Sign in with your Govee, Tuya Smart or LSC email and password. Choose your account country from a dropdown; LumiSync suggests your computer&apos;s region and handles account routing.</p>
          <p>Tuya and LSC password sign-in works without an Android app package or developer account. Account lists partially hide emails.</p>
          <a className="textLink" href={accountGuide}>Read account setup <ArrowRight aria-hidden="true" /></a>
        </div>
        <Screenshot name="accounts" alt="Tuya password sign-in with country selection and masked example accounts" caption="Personal sign-in, with connected accounts alongside." />
      </section>

      <section className="productSection productReverse" id="energy">
        <div className="productCopy">
          <h2>See what your<br />plug is drawing.</h2>
          <p>Open a supported Tuya or LSC smart plug to see power in watts, voltage and current. Readings refresh every five seconds while the inspector is visible.</p>
          <p>Load monthly energy totals in kWh and expand daily readings. Availability depends on what your device and account report; missing values stay marked as not reported.</p>
        </div>
        <Screenshot name="plug-energy" alt="Example smart plug with 215.1 watts, voltage, current and monthly energy use" caption="Live readings and energy history in the device inspector." />
      </section>

      <section className="download" id="download">
        <img src="/lumisync-app.png" alt="LumiSync app icon" />
        <h2>{`Download LumiSync ${version}.`}</h2>
        <p>Discover local devices or connect your vendor account. Prebuilt downloads include the runtime; Python is only needed for pip or source installs.</p>
        <div className="downloadGrid">
          <a className="downloadOption featured" href={downloads.windows}><FaWindows aria-hidden="true" /><span><strong>Windows</strong><small>Installer · x64</small></span><ArrowDownToLine aria-hidden="true" /></a>
          <a className="downloadOption" href={downloads.linux}><FaLinux aria-hidden="true" /><span><strong>Linux</strong><small>AppImage · x86_64</small></span><ArrowDownToLine aria-hidden="true" /></a>
          <a className="downloadOption" href={downloads.pypi}><FaPython aria-hidden="true" /><span><strong>Install with pip</strong><small>Python 3.11+ · advanced</small></span><ArrowRight aria-hidden="true" /></a>
        </div>
        <p className="requirements">Windows 10/11. The Linux AppImage requires glibc 2.35+. Screen sync works on X11 and is experimental on Wayland. macOS screen capture is experimental and unverified. It requires a Python install because there is no prebuilt Mac app.</p>
        <p className="releaseNote"><a href={releaseNotes}>Release notes</a> · <a href={accountGuide}>Account setup</a></p>
      </section>

      <footer>
        <a className="brand" href="#top"><img src="/lumisync-mark.png" alt="" /><span>LumiSync</span></a>
        <p>A Minlor project · Screen, sound, and light in sync.</p>
        <div><a href="https://github.com/Minlor/LumiSync">GitHub</a><a href={accountGuide}>Account setup</a><a href="https://pypi.org/project/lumisync/">PyPI</a><a href="https://ko-fi.com/Minlor">Support</a><a href="https://minlor.net">minlor.net</a></div>
      </footer>
    </main>
  );
}
