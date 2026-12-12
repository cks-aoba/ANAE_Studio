/**
 * Version facts shown on the Python SDK documentation page.
 *
 * The release version is injected at build time from the repository `VERSION`
 * file (`vite.anae-editor.config.ts` defines `__ANAE_VERSION__`), so the page
 * follows a release bump without a manual edit. The remaining values are the
 * contract versions the Python package, the JSON Schema and the FastAPI routes
 * declare; `scripts/check-version-consistency.py` fails when any of them stops
 * matching its source.
 */

declare const __ANAE_VERSION__: string | undefined;

/** ANAE Studio product and ANAE Python SDK release version (`VERSION`). */
export const RELEASE_VERSION: string =
  typeof __ANAE_VERSION__ === "string" ? __ANAE_VERSION__ : "0.3.0";

/** Public SoundGraph execution-schema version (`docs/contracts/anae-0.2.0.schema.json`). */
export const SOUNDGRAPH_SCHEMA_VERSION = "0.2.0";

/** Default subgraph-definition `schemaVersion` written for new definitions. */
export const SUBGRAPH_DEFINITION_VERSION = "0.3.0";

/** Project file format stored by the v4 project module. */
export const PROJECT_FORMAT_VERSION = "v4";

/** HTTP API path version served under `/api/anae/v1`. */
export const HTTP_API_VERSION = "v1";

/** Production module definitions in the shipped catalog. */
export const PRODUCTION_MODULE_COUNT = 28;

/** Wheel file the repository can build locally; not published on PyPI. */
export const SDK_WHEEL_NAME = `anae_sdk-${RELEASE_VERSION}-py3-none-any.whl`;
