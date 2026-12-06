// The site shows the version of the app it ships, read from the Python package
// at build time. The website lives in the LumiSync repository, so the package
// is one directory above the website project.
import { readFileSync } from "node:fs";

const VERSION_LINE = /^__version__\s*=\s*["']([^"']+)["']/m;
const VERSION_FORMAT = /^\d+\.\d+\.\d+(?:[-.+]?[0-9A-Za-z.]+)?$/;

/**
 * Read `__version__` from lumisync/__init__.py and fail loudly when it can't.
 *
 * @param {string | URL} initFile Path or file URL of lumisync/__init__.py.
 * @returns {string} The version, e.g. "1.0.1".
 */
export function readAppVersion(initFile) {
  let source;
  try {
    source = readFileSync(initFile, "utf8");
  } catch (error) {
    throw new Error(`Could not read the LumiSync version from ${initFile}: ${error.message}`);
  }
  const version = VERSION_LINE.exec(source)?.[1];
  if (!version || !VERSION_FORMAT.test(version)) {
    throw new Error(`Could not parse __version__ in ${initFile} (found ${JSON.stringify(version ?? null)}).`);
  }
  return version;
}

/**
 * The "major.minor" release line of a version: "1.0.1" -> "1.0".
 *
 * @param {string} version
 * @returns {string}
 */
export function releaseLine(version) {
  return version.split(".").slice(0, 2).join(".");
}
