/**
 * Lightweight, dependency-free TypeScript client for the ANAE HTTP API (v1).
 *
 * The service under `services/anae-api` exposes the formal Python SDK as the
 * authoritative Studio/Agent backend (see `docs/contracts/anae-http-api.md`).
 * This module is the browser/Node transport for that contract and nothing more:
 *
 * - no Node.js built-ins, no DOM-only APIs, no third-party packages;
 * - `fetch` is injected (or the global one is used) so the same code runs in a
 *   browser, in Node 24 and in tests with a fake transport;
 * - every response is unwrapped from `{ok: true, value}` / `{ok: false, error}`
 *   and every failure is mapped to an {@link AneApiError} carrying the HTTP
 *   status and the public contract error object.
 *
 * JSON payloads are typed with the public contract shapes (revision, commands,
 * SoundGraph, NodeDefinition) and audio responses are returned as `Blob`s whose
 * `X-ANAE-*` revision/WAV metadata is parsed for the caller.
 */

import type { SoundPlan, SoundPlanMapping, SoundPlanStatus } from "./sound-plan.ts";
import type {
  ModelTaskParams,
  ProjectHistoryEditRecord,
  SoundEditDiff,
  SoundEditDisplay,
  SoundEditModel,
  SoundEditNote,
  SoundEditPlan,
  SoundEditScope,
  SoundEditStatus,
} from "./edit-plan.ts";

/** SoundPlan v1 contract surface (M3-04); see `./sound-plan.ts`. */
export * from "./sound-plan.ts";
/** SoundEditPlan v1 contract surface (M3-05); see `./edit-plan.ts`. */
export * from "./edit-plan.ts";

/** Base path of the ANAE HTTP API v1. Same-origin by default. */
export const ANAE_API_BASE_PATH = "/api/anae/v1";

/** Public contract error codes (see `docs/contracts`). */
export type ContractErrorCode =
  | "INVALID_SCHEMA"
  | "INVALID_GRAPH"
  | "UNKNOWN_MODULE"
  | "NOT_FOUND"
  | "REVISION_CONFLICT"
  | "LOCKED_SCOPE"
  | "UNSUPPORTED_CAPABILITY"
  | "CANCELLED"
  | "INTERNAL";

/** Composite revision of one open project (SDK `session.revision()`). */
export interface Revision {
  readonly graphId: string;
  readonly graphRevision: number;
  readonly definitionRevision: number;
}

/** The public contract failure object carried on the wire. */
export interface ApiFailure {
  readonly code: ContractErrorCode | string;
  readonly message: string;
  readonly path?: string;
}

/** The public contract result envelope. */
export type Result<T> = { readonly ok: true; readonly value: T } | { readonly ok: false; readonly error: ApiFailure };

/* ------------------------------------------------------------------ */
/* Public contract data shapes                                         */
/* ------------------------------------------------------------------ */

export type Id = string;

export interface Endpoint {
  readonly nodeId: Id;
  readonly portId: Id;
}

export interface PortDefinition {
  readonly id: Id;
  readonly kind: "audio" | "control" | "event";
  readonly channels?: "mono" | "stereo" | "input";
}

export interface ParameterDefinition {
  readonly id: Id;
  readonly description: string;
  readonly unit: "Hz" | "s" | "dB" | "linear" | "ratio" | "semitone" | "unitless";
  readonly minimum: number;
  readonly maximum: number;
  readonly default: number;
  readonly automatable: boolean;
}

/** A physical module definition from the production catalog. */
export interface ModuleDefinition {
  readonly id: Id;
  readonly version: string;
  readonly description: string;
  readonly inputs: readonly PortDefinition[];
  readonly outputs: readonly PortDefinition[];
  readonly parameters: readonly ParameterDefinition[];
}

export interface EnvelopePoint {
  readonly timeSeconds: number;
  readonly value: number;
}

export type Envelope = readonly [EnvelopePoint, ...EnvelopePoint[]];

export interface NodeInstance {
  readonly id: Id;
  readonly moduleId: Id;
  readonly moduleVersion: string;
  readonly layerId?: Id;
  readonly parameters: Readonly<Record<Id, number>>;
  readonly envelopes?: Readonly<Record<Id, Envelope>>;
  readonly locked?: boolean;
}

export interface Layer {
  readonly id: Id;
  readonly name: string;
  readonly locked: boolean;
}

export interface Connection {
  readonly id: Id;
  readonly from: Endpoint;
  readonly to: Endpoint;
}

export type TimelineEvent =
  | { readonly id: Id; readonly type: "trigger"; readonly timeSeconds: number; readonly target: Endpoint }
  | {
      readonly id: Id;
      readonly type: "parameter.set";
      readonly timeSeconds: number;
      readonly nodeId: Id;
      readonly parameterId: Id;
      readonly value: number;
    };

/** Serialized SoundGraph as returned by `GET /projects/{sid}/graph`. */
export interface SoundGraph {
  readonly schemaVersion: string;
  readonly graphId: Id;
  readonly revision: number;
  readonly seed: number;
  readonly layers: readonly Layer[];
  readonly nodes: readonly NodeInstance[];
  readonly connections: readonly Connection[];
  readonly timeline: readonly TimelineEvent[];
  readonly output: Endpoint | null;
}

/** Graph edit operations accepted by `POST /projects/{sid}/commands`. */
export type GraphOperation =
  | { readonly type: "node.add"; readonly node: NodeInstance }
  | { readonly type: "node.remove"; readonly nodeId: Id }
  | { readonly type: "node.lock.set"; readonly nodeId: Id; readonly locked: boolean }
  | { readonly type: "connection.add"; readonly connection: Connection }
  | { readonly type: "connection.remove"; readonly connectionId: Id }
  | { readonly type: "parameter.set"; readonly nodeId: Id; readonly parameterId: Id; readonly value: number }
  | { readonly type: "envelope.set"; readonly nodeId: Id; readonly parameterId: Id; readonly points: Envelope | null }
  | { readonly type: "layer.add"; readonly layer: Layer }
  | { readonly type: "layer.lock.set"; readonly layerId: Id; readonly locked: boolean }
  | { readonly type: "timeline.add"; readonly event: TimelineEvent }
  | { readonly type: "timeline.remove"; readonly eventId: Id }
  | { readonly type: "output.set"; readonly output: Endpoint | null };

/** One entry of the session event stream (`GET /projects/{sid}/events`). */
export interface EventRecord {
  readonly sequence: number;
  readonly type: string;
  readonly revision: Revision;
  readonly payload: unknown;
}

/* ------------------------------------------------------------------ */
/* Request bodies                                                      */
/* ------------------------------------------------------------------ */

export interface CreateProjectRequest {
  readonly graphId?: string;
  readonly seed?: number;
}

export interface CanvasPoint {
  readonly x: number;
  readonly y: number;
}

export type LayoutMap = Readonly<Record<Id, CanvasPoint>>;

/**
 * Per-definition-version internal node layouts, keyed `"definitionId@version"`
 * (the approved v4 `definitionLayouts` field, M2-R-14c/10a).
 */
export type DefinitionLayoutMap = Readonly<Record<string, Readonly<Record<Id, CanvasPoint>>>>;

export interface DefinitionReference {
  readonly id: Id;
  readonly version: string;
}

export interface SampleBinding {
  readonly assetId: Id;
  readonly name?: string;
}

export interface EmbeddedAsset {
  readonly assetId: Id;
  readonly bytes: string;
  readonly format?: string;
  readonly name?: string;
  readonly sampleRate?: number;
  readonly channels?: number;
  readonly durationSeconds?: number;
  readonly [key: string]: unknown;
}

export interface SubgraphDefinitionRecord {
  readonly id: Id;
  readonly version: string;
  readonly [key: string]: unknown;
}

export interface GraphApplyCommand {
  readonly type: "graph.apply";
  readonly graphId?: Id;
  readonly commandId?: Id;
  readonly expectedRevision?: number;
  readonly operations: readonly GraphOperation[];
}

/** Document-level edit operations accepted by `POST /projects/{sid}/edits`. */
export type DocumentEditOperation =
  | { readonly type: "graph.apply"; readonly command: GraphApplyCommand }
  | { readonly type: "definition.put"; readonly definition: SubgraphDefinitionRecord }
  | {
      readonly type: "definition.edit";
      readonly id: Id;
      readonly version: string;
      readonly edits: readonly Readonly<Record<string, unknown>>[];
    }
  | { readonly type: "definition.remove"; readonly id: Id; readonly version: string }
  | {
      readonly type: "call.upgrade";
      readonly to: DefinitionReference;
      readonly callNodeIds?: readonly Id[];
      readonly parameterValues?: Readonly<Record<Id, Readonly<Record<Id, number>>>>;
    }
  | { readonly type: "asset.put"; readonly asset: EmbeddedAsset }
  | { readonly type: "asset.remove"; readonly assetId: Id }
  | {
      readonly type: "metadata.set";
      readonly layout?: LayoutMap;
      readonly nodeNames?: Readonly<Record<Id, string>>;
      readonly sampleBindings?: Readonly<Record<Id, SampleBinding>>;
      /** Approved v4 field: internal node layouts per `definitionId@version`. */
      readonly definitionLayouts?: DefinitionLayoutMap;
    };

export type CommitEditOperation = DocumentEditOperation | GraphOperation;

export interface ApplyCommandRequest {
  readonly operations: readonly GraphOperation[];
  readonly commandId?: string;
  readonly expectedRevision?: number;
  /** Session-initialisation writes can skip the undo history (M2.5-10h). */
  readonly recordHistory?: boolean;
}

export interface CommitEditRequest {
  readonly operations: readonly CommitEditOperation[];
  readonly editId?: string;
  readonly expectedGraphRevision?: number;
  readonly expectedDefinitionRevision?: number;
  /** Session-initialisation writes can skip the undo history (M2.5-10h). */
  readonly recordHistory?: boolean;
}

export interface SaveRequest {
  readonly path: string;
}

/** Options for `POST /projects/{sid}/render` and `/render/metadata`.
 *
 * The service exposes duration-based rendering only; internal frame counts are
 * derived by the SDK plan (the response still reports `frames`).
 */
export interface RenderOptions {
  readonly durationSeconds?: number;
  readonly sampleRate?: number;
  readonly blockFrames?: number;
  readonly channels?: number;
  readonly seed?: number;
  readonly expectedRevision?: number;
}

/** Options for `POST /projects/{sid}/preview` (audio bytes, unscaled). */
export interface PreviewOptions {
  readonly durationSeconds?: number;
  readonly sampleRate?: number;
  readonly channels?: number;
}

/* ------------------------------------------------------------------ */
/* Response values                                                     */
/* ------------------------------------------------------------------ */

/** One open project handle (`POST /projects`, `POST /projects/open`). */
export interface ProjectSummary {
  readonly sessionId: string;
  readonly revision: Revision;
  readonly graphId: string | null;
  readonly path: string | null;
}

/** `POST /projects/open` result: a summary plus the imported-project diagnostics.
 *
 * `reused: true` means the canonical project path already had an authoritative
 * open session in this service; the same `sessionId` is returned (M2.5-08a).
 */
export interface OpenedProject extends ProjectSummary {
  readonly diagnostics?: unknown;
  readonly reused?: boolean;
}

/** `GET /projects` entry. */
export interface SessionSummary extends ProjectSummary {
  readonly closed?: boolean;
}

/** `GET /projects/{sid}` result. */
export interface ProjectInfo extends ProjectSummary {
  readonly snapshot: unknown;
  readonly diagnostics?: unknown;
  readonly samples?: unknown;
}

/** `GET /projects/{sid}/graph` result. */
export interface GraphPayload {
  readonly revision: Revision;
  readonly graph: SoundGraph;
  readonly modules: readonly ModuleDefinition[];
}

/** `GET /projects/{sid}/events` result; `lastSequence` is the resumable cursor. */
export interface EventsPage {
  readonly events: readonly EventRecord[];
  readonly lastSequence: number;
  readonly revision: Revision;
}

/** `POST /projects/{sid}/commands` result. */
export interface CommandResult {
  readonly revision: Revision;
  readonly graph: SoundGraph;
  readonly replayed: boolean;
  /** Usable history depth after this command (M2.5-10h). */
  readonly history?: HistoryResult;
}

/** `POST /projects/{sid}/edits` result (definitions + receipt kept opaque here). */
export interface CommitEditResult {
  readonly revision: Revision;
  readonly graph: SoundGraph;
  readonly definitions: readonly unknown[];
  readonly receipt: unknown;
  readonly replayed: boolean;
  /** Usable history depth after this edit (M2.5-10h). */
  readonly history?: HistoryResult;
}

/** `POST /projects/{sid}/undo` and `/redo` result. */
export interface UndoResult {
  readonly revision: Revision;
  readonly graph: SoundGraph;
  readonly receipt: unknown;
  /** Usable history depth after the move (M2.5-10h). */
  readonly history?: HistoryResult;
}

/** Revision expectations for `/undo` and `/redo` (M2.5-10h). */
export interface HistoryExpectations {
  readonly expectedGraphRevision?: number;
  readonly expectedDefinitionRevision?: number;
}

/** `GET /projects/{sid}/history` result: how many history moves are possible. */
export interface HistoryResult {
  readonly undoDepth: number;
  readonly redoDepth: number;
}

/** `POST /projects/{sid}/save` result; `revision` is the revision written. */
export interface SaveResult {
  readonly path: string;
  readonly bytes: number;
  readonly sha256: string;
  readonly revision: Revision;
  readonly diagnostics?: unknown;
  /** M3-02b-2: whether a save-as copied the creative history, and the target
   * identity's current history version. Studio uses this to address the new
   * project's history with CAS instead of reusing the source project's version. */
  readonly historyCopied?: boolean;
  readonly historyCopyReason?: string | null;
  readonly history?: ProjectSaveHistoryInfo;
}

/** History version reported by `POST /projects/{sid}/save`. */
export interface ProjectSaveHistoryInfo {
  readonly state: "ok" | "missing" | "invalid" | "mismatch" | string;
  readonly copied: boolean;
  readonly savedAt: string | null;
  readonly versionId: string | null;
  readonly revision: number;
  readonly projectKey: string | null;
  /** M3-02g: the stored history SHA matched the pre-save project file SHA,
   * i.e. this project write is a trusted Studio save rather than an external
   * replacement. Omitted by older backends. */
  readonly previousFileShaMatched?: boolean;
  /** The saved project file's fingerprint now differs from the stored history
   * binding; the next history write relinks it without changing the CAS token. */
  readonly needsRelink?: boolean;
  readonly fileSha256?: string | null;
}

/** JSON projection returned by `POST /projects/{sid}/render/metadata`. */
export interface RenderMetadata {
  readonly revision: Revision;
  readonly revisionAfter?: Revision;
  readonly sampleRate?: number;
  readonly channels?: number;
  readonly frames?: number;
  readonly durationSeconds?: number;
  readonly wavBytes?: number;
  readonly wavSha256?: string;
  readonly stats?: unknown;
  readonly renderAllocations?: number;
  readonly blocks?: number;
  readonly elapsedMicroseconds?: number;
}

/** `POST /projects/{sid}/analyze` result. */
export interface Analysis {
  readonly revision: Revision;
  readonly frames: number;
  readonly channels: number;
  readonly sampleRate: number;
  readonly durationSeconds: number;
  readonly peak: number;
  readonly peakDbfs?: number;
  readonly rms: number;
  readonly rmsDbfs?: number;
  readonly frequencyEstimateHz?: number | null;
  readonly zeroCrossings?: number;
  readonly wavSha256?: string;
  readonly wavBytes?: number;
  readonly renderAllocations?: number;
}

/** Audio response (`/render`, `/preview`): bytes plus header-derived metadata. */
export interface RenderedWav {
  readonly wav: Blob;
  readonly revision: Revision;
  readonly wavSha256: string;
  readonly frames: number;
}

/** `GET /healthz` result. */
export interface HealthNativeStatus {
  readonly loaded: boolean;
  readonly path?: string;
  readonly sha256?: string;
  readonly buildJsonSha256?: string | null;
  readonly matchesBuildFingerprint?: boolean;
  readonly error?: ApiFailure | null;
}

/** `GET /healthz` result. */
export interface HealthPayload {
  readonly service: string;
  readonly native: HealthNativeStatus;
  readonly moduleCatalog: { readonly count: number; readonly sha256?: string | null };
  readonly sessions: readonly ProjectSummary[];
}

/** `POST /projects/{sid}/close` result. */
export interface CloseResult {
  readonly sessionId: string;
  readonly closed: boolean;
}

/* ------------------------------------------------------------------ */
/* Errors                                                              */
/* ------------------------------------------------------------------ */

/**
 * Failure of one ANAE HTTP call.
 *
 * Carries the HTTP status, the public contract `code`/`message`/`path` and the
 * raw `{code, message, path?}` failure object as received on the wire. A
 * protocol-level inconsistency (e.g. a missing revision header on an otherwise
 * successful render) is reported with `status: 0`.
 */
export class AneApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly path: string | undefined;
  readonly failure: ApiFailure;

  constructor(status: number, failure: ApiFailure) {
    super(failure.message);
    this.name = "AneApiError";
    this.status = status;
    this.code = failure.code;
    this.path = failure.path;
    this.failure = failure;
  }
}

/* ------------------------------------------------------------------ */
/* Code editor payloads (candidate)                                    */
/* ------------------------------------------------------------------ */

/** One parameter in the editor completion/catalog metadata. */
export interface CodeModuleParameter {
  readonly id: Id;
  readonly aliases: readonly string[];
  readonly description: string | null;
  readonly unit: string | null;
  readonly minimum: number | null;
  readonly maximum: number | null;
  readonly default: number | null;
  readonly automatable: boolean;
}

/** A module (or committed subgraph call shape) exposed to the editor. */
export interface CodeModule {
  readonly id: Id;
  readonly version: string;
  readonly key: string;
  readonly names: readonly string[];
  readonly description: string | null;
  readonly parameters: readonly CodeModuleParameter[];
  readonly inputs: readonly PortDefinition[];
  readonly outputs: readonly PortDefinition[];
}

/** `GET /projects/{sid}/code` value. */
export interface CodePayload {
  readonly language: "python";
  readonly dialect: string;
  readonly source: string;
  readonly revision: Revision;
  readonly modules: readonly CodeModule[];
}

/** One editor diagnostic with source positions. */
export interface CodeDiagnostic {
  readonly severity: "error" | "warning";
  readonly code: string;
  readonly message: string;
  readonly line: number;
  readonly column: number;
  readonly endLine: number;
  readonly endColumn: number;
  readonly path?: string | null;
}

/** `POST /code/validate` value. */
export interface CodeValidation {
  readonly valid: boolean;
  readonly dialect: string;
  readonly sourceLength: number;
  readonly diagnostics: readonly CodeDiagnostic[];
}

/** One completion item returned by `POST /code/complete`. */
export interface CodeCompletionItem {
  readonly label: string;
  readonly kind: string;
  readonly detail: string;
  readonly documentation: string;
  readonly insertText: string;
  readonly sortText: string;
}

/** `POST /code/complete` value (offsets are code-point indices). */
export interface CodeCompletion {
  readonly context: Readonly<Record<string, unknown>> & { readonly kind: string; readonly token: string };
  readonly replaceStart: number;
  readonly replaceEnd: number;
  readonly items: readonly CodeCompletionItem[];
}

/** One embedded sample entry in a code preview. */
export interface CodeSample {
  readonly assetId: Id;
  readonly name: string;
  readonly mimeType: string | null;
  readonly sampleRate: number | null;
  readonly durationSeconds: number | null;
  readonly channels: number | null;
}

/** `POST /code/preview` value: Python converted to visual graph data. */
export interface CodePreview {
  readonly valid: boolean;
  readonly dialect: string;
  readonly sourceLength: number;
  readonly diagnostics: readonly CodeDiagnostic[];
  readonly revision?: Revision;
  readonly graphId?: Id | null;
  readonly seed?: number | null;
  readonly graph?: SoundGraph;
  readonly definitions?: readonly Readonly<Record<string, unknown>>[];
  readonly samples?: readonly CodeSample[];
  readonly sampleBindings?: Readonly<Record<string, unknown>>;
  readonly layout?: Readonly<Record<string, unknown>>;
  readonly nodeNames?: Readonly<Record<string, string>>;
  readonly stats?: {
    readonly nodes: number;
    readonly connections: number;
    readonly definitions: number;
    readonly samples: number;
    readonly layers: number;
  };
}

/** `POST /code/apply` request. */
export interface CodeApplyRequest {
  readonly source: string;
  readonly expectedRevision?: number;
  readonly commandId?: string;
}

/** `POST /code/apply` value (one atomic graph command). */
export interface CodeApplyResult {
  readonly revision: Revision;
  readonly graph: SoundGraph;
  readonly receipt: unknown;
  readonly applied: { readonly operations: number };
  readonly sourceRevision: Revision;
}

/* ------------------------------------------------------------------ */
/* Agent Model Provider (M3-01)                                        */
/* ------------------------------------------------------------------ */

export type AgentProviderKind = "cloud" | "local" | "mock";

/** One provider preset from `GET /agent/providers` (protocol description only). */
export interface AgentProviderPreset {
  readonly id: string;
  readonly label: string;
  readonly kind: AgentProviderKind;
  readonly defaultBaseUrl: string;
  readonly defaultModel: string;
  readonly requiresApiKey: boolean;
  /** False until a real authorised key has verified the service here. */
  readonly verified: boolean;
  readonly note: string;
}

/** Advanced request parameters saved with one profile. */
export interface AgentProfileOptions {
  readonly temperature?: number | null;
  readonly top_p?: number | null;
  readonly max_output_tokens?: number | null;
  readonly timeout_ms?: number | null;
  readonly thinking?: boolean | null;
}

/** A saved BYOK profile as returned by the API; never carries the key itself. */
export interface AgentProfile {
  readonly id: string;
  readonly name: string;
  readonly kind: AgentProviderKind;
  readonly preset: string;
  readonly baseUrl: string;
  readonly modelId: string;
  readonly hasApiKey: boolean;
  readonly maskedKey: string | null;
  readonly options: AgentProfileOptions;
  readonly readOnly: boolean;
  readonly createdAt: string;
}

export interface AgentSettingsStatus {
  readonly contractVersion: string;
  readonly activeProfileId: string | null;
  readonly profiles: readonly AgentProfile[];
  readonly configured: boolean;
  readonly keyStorage: "protected" | "session";
  readonly settingsPersistent: boolean;
  readonly settingsPath: string;
  readonly loadFailed: boolean;
  readonly notice: string | null;
}

export interface AgentCapabilities {
  readonly streaming: boolean;
  readonly tools: boolean;
  readonly json_mode: boolean;
  readonly usage_reporting: boolean;
  readonly model_listing: boolean;
  readonly reasoning?: boolean;
  readonly max_context_tokens: number | null;
  readonly supported_parameters: readonly string[];
  readonly hidden_reasoning_ignored?: boolean;
  readonly syntheticUsage?: boolean;
  readonly providerId?: string;
  readonly kind?: AgentProviderKind;
  readonly model?: string;
  readonly requiresApiKey?: boolean;
  readonly verified?: boolean;
}

export interface AgentModelInfo {
  readonly id: string;
  readonly owned_by?: string | null;
  readonly context_tokens?: number | null;
}

export interface AgentTokenUsage {
  readonly input_tokens: number | null;
  readonly output_tokens: number | null;
  readonly total_tokens: number | null;
  readonly reported: boolean;
  readonly synthetic: boolean;
}

export interface AgentAttachmentRef {
  readonly kind: "image" | "audio";
  readonly name: string;
}

export interface AgentMessageError {
  readonly code: string;
  readonly message: string;
  readonly retryable?: boolean;
  readonly detail?: string;
}

export interface AgentConversationMessage {
  readonly id: string;
  readonly role: "user" | "assistant";
  readonly text: string;
  readonly createdAt: string;
  readonly runId: string | null;
  readonly status: string;
  readonly model: string | null;
  readonly provider: string | null;
  /** Provider-supplied reasoning text, kept separate from `text`. */
  readonly reasoning?: string | null;
  readonly usage: AgentTokenUsage | null;
  readonly error: AgentMessageError | null;
  readonly attachments: readonly AgentAttachmentRef[];
  /** M3-02c: structured sound draft produced by a host task (summary only). */
  readonly draft?: AgentDraftSummary | null;
}

/** One conversation as persisted in a project's creative history (M3-02b). */
export interface ProjectHistoryMessage {
  readonly id: string;
  readonly role: "user" | "assistant";
  readonly text: string;
  readonly createdAt: string;
  readonly status: string;
  readonly runId?: string | null;
  readonly model?: string | null;
  readonly provider?: string | null;
  /** Persisted usage uses camelCase counters (no provider metadata). */
  readonly usage?: Readonly<Record<string, number | null>> | null;
  readonly attachments: readonly AgentAttachmentRef[];
  readonly draft?: AgentDraftSummary | null;
}

export interface ProjectHistoryConversation {
  readonly id: string;
  readonly title: string;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly messages: readonly ProjectHistoryMessage[];
}

export interface ProjectHistoryRunSummary {
  readonly runId: string;
  readonly conversationId: string;
  readonly status: string;
  readonly providerId: string;
  readonly model: string;
  readonly startedAt?: string;
  readonly finishedAt?: string | null;
  readonly latencyMs?: number | null;
  readonly firstTokenMs?: number | null;
  readonly usage?: Readonly<Record<string, number | null>> | null;
  readonly errorCode?: string | null;
}

export interface ProjectHistoryDraft {
  readonly draftId: string;
  readonly conversationId: string;
  readonly baseGraphRevision: number | null;
  readonly status: "created" | "applied" | "discarded" | "expired";
  readonly createdAt: string;
  readonly summary?: string;
  readonly operationCount: number;
  readonly code?: string | null;
  readonly diagnostics?: readonly Readonly<Record<string, unknown>>[];
  readonly instruction?: string;
  readonly operations?: readonly Readonly<Record<string, unknown>>[];
  readonly draftGraphRevision?: number | null;
  readonly model?: string | null;
  readonly provider?: string | null;
  readonly usage?: Readonly<Record<string, number | null>> | null;
  readonly latencyMs?: number | null;
  /** M3-03: real execution summary persisted with the draft. */
  readonly execution?: AgentDraftExecution | null;
  /** M3-05: create or edit; older drafts have no field and are `create`. */
  readonly mode?: "create" | "edit";
  /** M3-05: links this draft to one `edits[]` record. */
  readonly editId?: string | null;
}

/** Lifecycle status of one persisted plan record (M3-04).
 *
 * `unsupported-version` is a reader-side degradation: a plan whose
 * `schemaVersion` this build does not know is kept read-only instead of being
 * dropped, so an old project still opens and the Studio can explain why the
 * plan cannot be applied. */
export type ProjectHistoryPlanStatus = SoundPlanStatus | "unsupported-version";

/** One persisted plan record in the project's creative history (M3-04).
 *
 * Matches `_PLAN_RECORD_KEYS` in `services/anae-api/anae_agent/history.py`.
 * The plan body rides along unchanged; `mapping` is the host verification that
 * ties it to the candidate graph it produced. */
export interface ProjectHistoryPlanRecord {
  readonly planId: string;
  readonly plan: SoundPlan;
  readonly mapping: SoundPlanMapping | null;
  readonly draftId: string | null;
  readonly status: ProjectHistoryPlanStatus;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly appliedRevision: number | null;
  readonly appliedAt: string | null;
  readonly conversationId: string | null;
}

/** The persisted creative history of one project (`.anae/history/...`). */
export interface ProjectHistoryBundle {
  readonly format: "anae-project-history";
  readonly version: 1;
  readonly project: {
    readonly key: string;
    readonly path: string;
    readonly fileName: string;
    readonly graphId: string | null;
    readonly createdAt: string;
    readonly fileSha256?: string | null;
  };
  readonly savedAt: string;
  /** Persisted write version (additive to v1; absent in histories written by
   * the first M3-02b build and in client-built bundles). */
  readonly revision?: number;
  readonly writeId?: string | null;
  readonly conversations: readonly ProjectHistoryConversation[];
  readonly runs: readonly ProjectHistoryRunSummary[];
  readonly drafts: readonly ProjectHistoryDraft[];
  /** M3-04: sound design plans (additive v1 field; absent in older bundles). */
  readonly plans?: readonly ProjectHistoryPlanRecord[];
  /** M3-05: iterative-edit records (additive v1 field; absent in older bundles). */
  readonly edits?: readonly ProjectHistoryEditRecord[];
  readonly checkpoints: readonly Readonly<Record<string, unknown>>[];
}

export interface ProjectHistoryStatus {
  readonly state: "ok" | "missing" | "invalid" | "mismatch" | "unsaved";
  readonly message: string;
  readonly savedAt: string | null;
  /** Opaque version changed by every accepted write; CAS token. */
  readonly versionId?: string | null;
  /** Monotonic per-project history revision. */
  readonly revision?: number;
}

export interface ProjectHistorySnapshot {
  readonly bundle: ProjectHistoryBundle;
  readonly status: ProjectHistoryStatus;
}

/** CAS expectation for a history write.
 *
 * `expectedVersionId` is the authoritative persisted write version (use `null`
 * to expect no history). `expectedSavedAt` is the legacy token kept for old
 * clients; new code must send `expectedVersionId`. */
export interface ProjectHistoryExpectation {
  readonly expectedVersionId?: string | null;
  readonly expectedSavedAt?: string | null;
}

export interface ProjectHistorySaved {
  readonly savedAt: string;
  readonly versionId?: string;
  readonly revision?: number;
  readonly path: string;
  readonly projectKey: string;
  readonly bytes: number;
  readonly conversations: number;
  readonly drafts: number;
  readonly runs: number;
  /** M3-04: number of plan records accepted by this write. */
  readonly plans?: number;
  /** M3-05: number of edit records accepted by this write. */
  readonly edits?: number;
}

export interface AgentDraftSummary {
  readonly draftId: string;
  readonly summary: string;
  readonly operationCount: number;
  readonly baseGraphRevision: number | null;
  readonly status: "created" | "applied" | "discarded" | "expired";
}

/**
 * One plan in the project's plan list (`GET .../agent/plans`).
 *
 * The service returns each persisted plan in full (canonical body + host
 * identity + `mapping`), so this is an alias of {@link SoundPlan}. If the list
 * ever starts projecting a smaller summary, narrow it here without touching
 * callers that only read plan identity fields.
 */
export type AgentPlanSummary = SoundPlan;

export interface AgentSoundDraftDiff {
  readonly addedNodes: readonly { readonly id: string; readonly moduleId: string }[];
  readonly removedNodes: readonly { readonly id: string; readonly moduleId: string }[];
  readonly addedConnections: readonly Readonly<Record<string, unknown>>[];
  readonly removedConnections: readonly { readonly id: string }[];
  readonly changedParameters: readonly {
    readonly nodeId: string;
    readonly parameterId: string;
    readonly before: unknown;
    readonly after: unknown;
  }[];
  readonly outputChanged: boolean;
  readonly outputBefore: unknown;
  readonly outputAfter: unknown;
}

export interface AgentSoundDraft {
  readonly draftId: string;
  readonly conversationId: string | null;
  readonly instruction: string;
  readonly summary: string;
  readonly operations: readonly Readonly<Record<string, unknown>>[];
  readonly operationCount: number;
  readonly code: string | null;
  readonly diff: AgentSoundDraftDiff | null;
  readonly baseGraphRevision: number | null;
  readonly draftGraphRevision: number | null;
  readonly model: string | null;
  readonly provider: string | null;
  readonly usage: AgentTokenUsage | null;
  readonly latencyMs: number | null;
  readonly createdAt: string;
  readonly status: "created" | "applied" | "discarded" | "expired";
  /** M3-03: real execution record (isolation, attempts, repair, resources). */
  readonly execution?: AgentDraftExecution | null;
  readonly diagnostics?: readonly Readonly<Record<string, unknown>>[];
  /** M3-04: the host-validated design plan this draft was built from. */
  readonly plan?: SoundPlan | null;
  /** M3-04: host-checked mapping from the plan to the candidate graph. */
  readonly mapping?: SoundPlanMapping | null;
  /** M3-05: create vs local edit; older drafts are `create`. */
  readonly mode?: "create" | "edit";
  /** M3-05: the host edit-record id of an edit draft (null for creation). */
  readonly editId?: string | null;
  /** M3-05: the local-edit plan this draft implements (edit drafts only). */
  readonly editPlan?: SoundEditPlan | null;
  /** M3-05: host-verified semantic difference between base and candidate. */
  readonly editDiff?: SoundEditDiff | null;
  /** M3-05: host scope/preserve/shared-impact verdict (without the full diff). */
  readonly editScope?: SoundEditScope | null;
  /** M3-05: non-blocking honesty notes (e.g. a static parameter under an envelope). */
  readonly editNotes?: readonly SoundEditNote[];
  /** M3-05: referenced applied SoundPlan id (edit drafts). */
  readonly planId?: string | null;
  /** M3-05a: UI-ready edit facts (units, current values, resolved layers). */
  readonly editDisplay?: SoundEditDisplay | null;
  /** M3-05a: effective model parameters that produced this draft. */
  readonly modelParams?: ModelTaskParams | null;
}

/** One model/validation/execution attempt inside a draft task (M3-03). */
export interface AgentDraftAttempt {
  readonly attempt: number;
  readonly repair: boolean;
  readonly outcome: "accepted" | "rejected" | string;
  readonly stage?: string;
  readonly diagnostics?: readonly Readonly<Record<string, unknown>>[];
  readonly resources?: AgentDraftResources;
  readonly durationMs?: number;
  readonly stopReason?: string;
}

export interface AgentDraftIsolation {
  readonly mode: "appcontainer" | "job_limited" | "unavailable" | string;
  readonly verified: boolean;
  readonly warnings?: readonly string[];
  readonly detail?: Readonly<Record<string, unknown>>;
}

export interface AgentDraftRepair {
  readonly budget: number;
  readonly used: number;
  readonly stopReason: string;
  /** M3-05: edit-mode stop reason details (scope verdict, mode). */
  readonly mode?: string;
  readonly scope?: {
    readonly passed?: boolean;
    readonly violations?: readonly string[];
    readonly preserveFailed?: number;
  };
}

export interface AgentDraftResources {
  readonly wallMs: number;
  readonly cpuMs: number;
  readonly peakMemoryBytes: number;
  readonly outputBytes: number;
}

/**
 * Planning side of a draft run (M3-04, `execution.planning`).
 *
 * At most one dedicated planning model call is ever made; a candidate plan
 * reused from the route costs no extra call (`source: "reused"`).
 */
export interface AgentDraftPlanning {
  readonly calls: number;
  /** `model` for the dedicated planning call, `reused` for a route candidate,
   * `edit-plan` for the M3-05 local-edit planning call. */
  readonly source: "model" | "reused" | string;
  readonly planId?: string | null;
  readonly editId?: string | null;
  readonly latencyMs?: number;
  readonly validationMs?: number;
  readonly budget?: number;
  readonly usage?: Readonly<Record<string, number | null>> | null;
}

/** The real execution record attached to a sound draft (M3-03). */
export interface AgentDraftExecution {
  readonly status?: "ok" | "failed" | string;
  readonly taskId?: string;
  readonly mode: string;
  readonly isolation: AgentDraftIsolation;
  readonly hostVerified?: boolean;
  readonly graphId?: string | null;
  readonly baseGraphRevision?: number | null;
  readonly baseDefinitionRevision?: number | null;
  readonly attempts?: readonly AgentDraftAttempt[];
  readonly repair?: AgentDraftRepair;
  readonly resources?: AgentDraftResources;
  readonly startedAt?: string;
  readonly finishedAt?: string;
  readonly durationMs?: number;
  readonly stopReason?: string;
  readonly codeSha256?: string | null;
  readonly graphSha256?: string | null;
  readonly modelCalls?: number;
  readonly isolationVerified?: boolean;
  /** M3-04: real planning call accounting (budget 1). */
  readonly planning?: AgentDraftPlanning | null;
}

export interface AgentDraftTaskStart {
  readonly taskId: string;
  readonly conversationId: string;
  readonly sessionId: string;
  /** M3-05: which pipeline the task actually runs (`create` for older hosts). */
  readonly mode?: "create" | "edit";
}

export interface AgentDraftTaskEvent {
  readonly sequence: number;
  readonly type:
    | "draft.started"
    | "context.prepared"
    | "model.requested"
    | "model.completed"
    | "validation.started"
    | "validation.failed"
    | "repair.started"
    | "repair.completed"
    | "execution.started"
    | "execution.completed"
    | "execution.failed"
    | "draft.building"
    | "draft.created"
    | "draft.completed"
    | "draft.failed"
    | "draft.cancelled"
    /* M3-04 SoundPlan v1 events (additive to the M3-03 draft-task stream). */
    | "plan.started"
    | "plan.validated"
    | "plan.created"
    | "plan.failed"
    | "plan.cancelled"
    | "plan.mapping"
    | "plan.partial"
    /* M3-05 iterative-edit events (additive to the same draft-task stream). */
    | "edit.started"
    | "edit.targets.located"
    | "edit.dependencies.checked"
    | "edit.plan.created"
    | "edit.plan.failed"
    | "edit.clarification"
    | "edit.diff.computed"
    | "edit.render.checked"
    | "edit.constraints.checked";
  readonly timestamp: string;
  /** Type-specific payload; readers ignore unknown fields (M3-04 adds `plan`
   * to `plan.created`/`draft.created` and `mapping` to `draft.created`). */
  readonly payload: Readonly<Record<string, unknown>> & {
    readonly plan?: SoundPlan | null;
    readonly mapping?: SoundPlanMapping | null;
    readonly editPlan?: SoundEditPlan | null;
    readonly editId?: string | null;
  };
}

export interface AgentDraftCreated {
  readonly draft: AgentSoundDraft;
  readonly conversation: AgentConversation | null;
  readonly events: readonly {
    readonly type: string;
    readonly at: string;
    readonly payload: Readonly<Record<string, unknown>>;
  }[];
  readonly model: string | null;
  readonly provider: string | null;
  readonly usage: AgentTokenUsage | null;
  readonly latencyMs: number | null;
  /** M3-05: local-edit sync responses additionally carry the edit plan/scope. */
  readonly mode?: "create" | "edit";
  readonly editId?: string | null;
  readonly editPlan?: SoundEditPlan | null;
  readonly editScope?: SoundEditScope | null;
  readonly editDiff?: SoundEditDiff | null;
  readonly editNotes?: readonly SoundEditNote[];
}

export interface AgentDraftApplied {
  readonly draftId: string;
  readonly status: "applied";
  readonly revision: Revision;
  readonly graph: SoundGraph;
  readonly receipt: unknown;
  readonly history: unknown;
  /** M3-05: present on edit drafts (the original plan record stays untouched). */
  readonly mode?: "create" | "edit";
  readonly editId?: string | null;
  readonly edit?: {
    readonly editId: string;
    readonly status: SoundEditStatus;
    readonly appliedRevision: number | null;
    readonly appliedAt: string | null;
    readonly editType: string | null;
    readonly editPlan: SoundEditPlan;
    readonly scopeCheck: Readonly<Record<string, unknown>> | null;
  } | null;
}

export interface AgentConversation {
  readonly id: string;
  readonly title: string;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly messages: readonly AgentConversationMessage[];
}

export interface AgentConversationSummary {
  readonly id: string;
  readonly title: string;
  readonly createdAt: string;
  readonly updatedAt: string;
  readonly messageCount: number;
  readonly lastStatus: string | null;
}

/** One agent execution event (frozen envelope, see docs/contracts). */
export interface AgentEvent {
  readonly eventId: string;
  readonly runId: string;
  readonly conversationId: string;
  readonly sequence: number;
  readonly timestamp: string;
  readonly type:
    | "agent.started"
    | "model.requested"
    | "model.delta"
    | "model.reasoning"
    | "model.usage"
    | "model.completed"
    | "agent.completed"
    | "agent.cancelled"
    | "agent.failed";
  readonly payload: Readonly<Record<string, unknown>>;
}

export interface AgentRunStart {
  readonly runId: string;
  readonly conversationId: string;
  readonly userMessageId: string;
  readonly providerId: string;
  readonly kind: AgentProviderKind;
  readonly model: string;
}

export interface AgentRunSnapshot {
  readonly runId: string;
  readonly conversationId: string;
  readonly status: "running" | "completed" | "cancelled" | "failed";
  readonly terminal: boolean;
  readonly providerId: string;
  readonly kind: AgentProviderKind;
  readonly profileId: string;
  readonly model: string;
  readonly createdAt: string;
  readonly finishedAt: string | null;
  readonly usage: AgentTokenUsage | null;
  readonly finishReason: string | null;
  readonly reasoning?: string | null;
  readonly firstTokenMs: number | null;
  readonly latencyMs: number | null;
  readonly error: AgentMessageError | null;
  readonly events: readonly AgentEvent[];
}

export interface AgentConnectionTestResult {
  readonly ok: boolean;
  readonly message: string;
  readonly model: string | null;
  readonly latencyMs: number | null;
  readonly detail: string | null;
  readonly profileId: string | null;
  readonly capabilities: AgentCapabilities;
}

export interface AgentModelsResult {
  readonly models: readonly AgentModelInfo[];
  readonly supported: boolean;
  readonly message: string;
  readonly profileId?: string;
}

/** Body accepted by `POST`/`PATCH /agent/settings/profiles`. */
export interface AgentProfileInput {
  readonly name?: string;
  readonly kind?: AgentProviderKind;
  readonly preset?: string;
  readonly baseUrl?: string;
  readonly modelId?: string;
  /** Omit to keep the stored key (only while the endpoint is unchanged). */
  readonly apiKey?: string;
  readonly options?: {
    readonly temperature?: number;
    readonly topP?: number;
    readonly maxOutputTokens?: number;
    readonly timeoutMs?: number;
    readonly thinking?: boolean;
  };
}

/** Body accepted by `POST /agent/settings/test` (saved profile or candidate). */
export interface AgentConnectionTestInput extends AgentProfileInput {
  readonly profileId?: string;
}

export interface AgentMessageInput {
  readonly text: string;
  readonly attachments?: readonly AgentAttachmentRef[];
  readonly profileId?: string;
  /** Per-message override for the service thinking switch. */
  readonly thinking?: boolean;
  /** Read-only project context prepared by the unified router. */
  readonly context?: string;
}

export interface AgentRouteResult {
  readonly action: "chat" | "project" | "draft";
  /** M3-05: for `draft`, whether this is a new sound (`create`) or a local edit
   * on the existing project (`edit`). Older hosts omit it. */
  readonly mode?: "create" | "edit" | null;
  readonly instruction: string;
  readonly reason: string;
  readonly context: string;
  readonly model: string | null;
  readonly provider: string | null;
  readonly usage: AgentTokenUsage | null;
  readonly latencyMs: number | null;
}

export interface AgentStreamOptions {
  /** Only events after this sequence are delivered (resume after a refresh). */
  readonly after?: number;
  readonly signal?: AbortSignal;
  /** Called for every event in sequence order; late duplicates are dropped. */
  readonly onEvent: (event: AgentEvent) => void;
}

/* ------------------------------------------------------------------ */
/* Client options / surface                                            */
/* ------------------------------------------------------------------ */

export interface AneApiClientOptions {
  /** Base URL; defaults to the same-origin {@link ANAE_API_BASE_PATH}. */
  readonly baseUrl?: string;
  /** Transport override (tests, servers, proxies); defaults to global `fetch`. */
  readonly fetch?: typeof fetch;
}

/** Typed client for `/api/anae/v1`; see {@link createAneApiClient}. */
export interface AneApiClient {
  /** Normalized base URL in use (without a trailing slash). */
  readonly baseUrl: string;
  health(): Promise<HealthPayload>;
  modules(): Promise<readonly ModuleDefinition[]>;
  createProject(request?: CreateProjectRequest): Promise<ProjectSummary>;
  openProject(path: string): Promise<OpenedProject>;
  dialogOpenProject(): Promise<{ path: string | null; cancelled: boolean }>;
  dialogSaveProject(suggestedName: string): Promise<{ path: string | null; cancelled: boolean }>;
  listProjects(): Promise<readonly SessionSummary[]>;
  project(sessionId: string): Promise<ProjectInfo>;
  graph(sessionId: string): Promise<GraphPayload>;
  code(sessionId: string): Promise<CodePayload>;
  validateCode(sessionId: string, request: { readonly source: string }): Promise<CodeValidation>;
  completeCode(sessionId: string, request: { readonly source: string; readonly offset: number }): Promise<CodeCompletion>;
  previewCode(sessionId: string, request: { readonly source: string }): Promise<CodePreview>;
  applyCode(sessionId: string, request: CodeApplyRequest): Promise<CodeApplyResult>;
  events(sessionId: string, after?: number): Promise<EventsPage>;
  applyCommand(sessionId: string, request: ApplyCommandRequest): Promise<CommandResult>;
  commitEdit(sessionId: string, request: CommitEditRequest): Promise<CommitEditResult>;
  undo(sessionId: string, expectations?: HistoryExpectations): Promise<UndoResult>;
  /** Re-apply the last undone operation (M2.5-10f-02). */
  redo(sessionId: string, expectations?: HistoryExpectations): Promise<UndoResult>;
  /** Usable undo/redo depth of one session. */
  history(sessionId: string): Promise<HistoryResult>;
  save(sessionId: string, request: SaveRequest | string): Promise<SaveResult>;
  renderWav(sessionId: string, options?: RenderOptions): Promise<RenderedWav>;
  previewWav(sessionId: string, options?: PreviewOptions): Promise<RenderedWav>;
  renderMetadata(sessionId: string, options?: RenderOptions): Promise<RenderMetadata>;
  analyze(sessionId: string, options?: RenderOptions): Promise<Analysis>;
  close(sessionId: string): Promise<CloseResult>;

  /* M3-01 Model Provider ------------------------------------------------- */

  agentProviders(): Promise<{
    readonly providers: readonly AgentProviderPreset[];
    readonly capabilityNote: string;
  }>;
  agentSettings(): Promise<AgentSettingsStatus>;
  saveAgentProfile(request: AgentProfileInput, profileId?: string): Promise<AgentSettingsStatus>;
  deleteAgentProfile(profileId: string): Promise<AgentSettingsStatus>;
  activateAgentProfile(profileId: string): Promise<AgentSettingsStatus>;
  testAgentConnection(request: AgentConnectionTestInput): Promise<AgentConnectionTestResult>;
  agentModels(profileId?: string): Promise<AgentModelsResult>;
  /** List models for unsaved form fields (no profile write required). */
  listAgentModelsForDraft(request: AgentConnectionTestInput): Promise<AgentModelsResult>;
  agentCapabilities(profileId?: string): Promise<AgentCapabilities>;
  agentStats(): Promise<Readonly<Record<string, unknown>>>;
  createAgentConversation(title?: string): Promise<AgentConversation>;
  listAgentConversations(): Promise<readonly AgentConversationSummary[]>;
  getAgentConversation(conversationId: string): Promise<AgentConversation>;
  sendAgentMessage(conversationId: string, request: AgentMessageInput): Promise<AgentRunStart>;
  cancelAgentRun(runId: string): Promise<{ readonly runId: string; readonly status: string; readonly cancelled: boolean }>;
  agentRunSnapshot(runId: string): Promise<AgentRunSnapshot>;
  /** Follow one run's SSE stream until a terminal event arrives. */
  streamAgentRun(runId: string, options: AgentStreamOptions): Promise<void>;

  /* M3-02b Project creative history ----------------------------------- */

  projectHistory(sessionId: string): Promise<ProjectHistorySnapshot>;
  saveProjectHistory(sessionId: string, bundle: ProjectHistoryBundle,
                     expected?: ProjectHistoryExpectation): Promise<ProjectHistorySaved>;
  clearProjectHistory(sessionId: string): Promise<{ readonly removed: boolean }>;
  importAgentConversation(payload: {
    readonly id?: string;
    readonly title?: string;
    readonly createdAt?: string;
    readonly updatedAt?: string;
    readonly messages: readonly ProjectHistoryMessage[];
  }): Promise<AgentConversation>;

  /* M3-02c SDK programming drafts -------------------------------------- */

  createSoundDraft(sessionId: string, request: {
    readonly instruction: string;
    readonly conversationId?: string;
    readonly profileId?: string;
    readonly expectedGraphRevision?: number;
    readonly mode?: "create" | "edit";
  }): Promise<AgentDraftCreated>;
  /** Unified agent entry: let the model choose chat / project question / draft. */
  routeAgentMessage(sessionId: string, request: {
    readonly text: string;
    readonly conversationId?: string;
  }): Promise<AgentRouteResult>;
  startSoundDraftTask(sessionId: string, request: {
    readonly instruction: string;
    readonly conversationId?: string;
    readonly profileId?: string;
    readonly expectedGraphRevision?: number;
    /** M3-05: explicit pipeline choice. When omitted, the host uses the memory
     * of the last `routeAgentMessage` call for the same instruction, else
     * `create`. */
    readonly mode?: "create" | "edit";
    readonly repairDiagnostics?: readonly Readonly<Record<string, unknown>>[];
    readonly repairOperations?: readonly Readonly<Record<string, unknown>>[];
  }): Promise<AgentDraftTaskStart>;
  streamSoundDraftTask(taskId: string, sessionId: string, options: {
    readonly after?: number;
    readonly signal?: AbortSignal;
    readonly onEvent: (event: AgentDraftTaskEvent) => void;
  }): Promise<void>;
  cancelSoundDraftTask(sessionId: string, taskId: string): Promise<{ readonly taskId: string; readonly cancelled: boolean }>;
  applySoundDraft(sessionId: string, draftId: string,
                  request?: { readonly expectedGraphRevision?: number }): Promise<AgentDraftApplied>;
  /** Render an unapplied draft with the native engine (no project change). */
  /** Draft preview accepts 0 < durationSeconds <= 60. Both sides use the same length. */
  previewSoundDraft(sessionId: string, draftId: string,
                    options?: { readonly durationSeconds?: number;
                                readonly sampleRate?: number;
                                readonly channels?: number;
                                /** M3-05 A/B: `base` renders the current project,
                                 * `candidate` (default) the draft candidate. Same
                                 * duration/sample-rate/channels on both sides. */
                                readonly side?: "base" | "candidate" }): Promise<RenderedWav>;
  discardSoundDraft(sessionId: string, draftId: string): Promise<{ readonly draftId: string; readonly status: string }>;

  /* M3-04 SoundPlan v1 ------------------------------------------------- */

  /** List the plans persisted for this project, oldest first. */
  listAgentPlans(sessionId: string): Promise<AgentPlanSummary[]>;
  /** Read one persisted plan (including its host-checked `mapping`).
   *
   * The document is returned exactly as the host wrote it; use `parseSoundPlan`
   * before rendering and `unknownPlanVersion` to detect a read-only old plan. */
  getAgentPlan(sessionId: string, planId: string): Promise<{ plan: SoundPlan }>;

  /* M3-05 Iterative Editing -------------------------------------------- */

  /** List this project's edit records, oldest first (in-memory + saved history). */
  listAgentEdits(sessionId: string): Promise<readonly ProjectHistoryEditRecord[]>;
  /** Read one edit record (intent, plan, base/applied revisions, scope verdict). */
  getAgentEdit(sessionId: string, editId: string): Promise<{ edit: ProjectHistoryEditRecord }>;
}

/** Header names carrying the composite revision. */
const REVISION_HEADER = {
  graphId: "X-ANAE-Graph-Id",
  graphRevision: "X-ANAE-Graph-Revision",
  definitionRevision: "X-ANAE-Definition-Revision",
} as const;

const WAV_SHA_HEADER = "X-ANAE-Wav-Sha256";
const FRAMES_HEADER = "X-ANAE-Frames";

/* ------------------------------------------------------------------ */
/* Small helpers                                                       */
/* ------------------------------------------------------------------ */

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function isRevision(value: unknown): value is Revision {
  if (!isRecord(value)) return false;
  return (
    typeof value["graphId"] === "string" &&
    typeof value["graphRevision"] === "number" &&
    typeof value["definitionRevision"] === "number"
  );
}

function normalizeBaseUrl(baseUrl: string | undefined): string {
  const raw = (baseUrl ?? "").trim();
  if (raw === "") return ANAE_API_BASE_PATH;
  const trimmed = raw.replace(/\/+$/, "");
  // `?api=http://host:port` is accepted as an origin override.
  if (/^https?:\/\/[^/]+$/.test(trimmed)) return `${trimmed}${ANAE_API_BASE_PATH}`;
  return trimmed.startsWith("/") || /^https?:\/\//.test(trimmed) ? trimmed : `/${trimmed}`;
}

function sessionPath(sessionId: string): string {
  if (typeof sessionId !== "string" || sessionId.trim() === "") {
    throw new TypeError("A non-empty ANAE session id is required.");
  }
  return `/projects/${encodeURIComponent(sessionId)}`;
}

function revisionFromHeaders(headers: Headers): Revision | undefined {
  const graphId = headers.get(REVISION_HEADER.graphId);
  const graphRevision = headers.get(REVISION_HEADER.graphRevision);
  const definitionRevision = headers.get(REVISION_HEADER.definitionRevision);
  if (graphId === null || graphRevision === null || definitionRevision === null) return undefined;
  const graph = Number(graphRevision);
  const definition = Number(definitionRevision);
  if (!Number.isFinite(graph) || !Number.isFinite(definition)) return undefined;
  return { graphId, graphRevision: graph, definitionRevision: definition };
}

function failureFromBody(body: unknown, status: number, statusText: string): ApiFailure {
  if (isRecord(body) && body["ok"] === false && isRecord(body["error"])) {
    const raw = body["error"];
    if (typeof raw["code"] === "string" && typeof raw["message"] === "string") {
      const failure: ApiFailure =
        typeof raw["path"] === "string" ? { code: raw["code"], message: raw["message"], path: raw["path"] } : { code: raw["code"], message: raw["message"] };
      return failure;
    }
  }
  const fallback = `HTTP ${status}${statusText ? ` ${statusText}` : ""}`;
  if (typeof body === "string" && body.trim() !== "") {
    return { code: "INTERNAL", message: `${fallback}: ${body.trim().slice(0, 240)}` };
  }
  return { code: "INTERNAL", message: fallback };
}

function protocolFailure(message: string): AneApiError {
  return new AneApiError(0, { code: "INTERNAL", message });
}

function expectRecord(value: unknown, context: string): Record<string, unknown> {
  if (!isRecord(value)) throw protocolFailure(`Malformed ${context} response: expected a JSON object.`);
  return value;
}

function expectArray(value: unknown, context: string): readonly unknown[] {
  if (!Array.isArray(value)) throw protocolFailure(`Malformed ${context} response: expected an array.`);
  return value;
}

/* ------------------------------------------------------------------ */
/* Client factory                                                      */
/* ------------------------------------------------------------------ */

type JsonRequest = {
  readonly method: "GET" | "POST" | "PUT" | "PATCH" | "DELETE";
  readonly body?: unknown;
};

/**
 * Create a typed client for the ANAE HTTP API (v1).
 *
 * @example same-origin browser page:
 * ```ts
 * const client = createAneApiClient();
 * const { sessionId, revision } = await client.createProject({ graphId: "demo" });
 * ```
 *
 * @example tests / a different origin:
 * ```ts
 * const client = createAneApiClient({ baseUrl: "http://127.0.0.1:5199/api/anae/v1", fetch: fakeFetch });
 * ```
 */
export function createAneApiClient(options: AneApiClientOptions = {}): AneApiClient {
  const baseUrl = normalizeBaseUrl(options.baseUrl);
  const injectedFetch = options.fetch;
  const transport = injectedFetch ?? globalThis.fetch;
  if (typeof transport !== "function") {
    throw new Error("createAneApiClient needs a fetch implementation (global fetch is unavailable).");
  }

  async function send(path: string, request: JsonRequest): Promise<Response> {
    const headers: Record<string, string> = { accept: request.method === "GET" ? "application/json" : "application/json, audio/wav" };
    let body: string | undefined;
    if (request.method !== "GET") {
      headers["content-type"] = "application/json";
      body = JSON.stringify(request.body ?? {});
    }
    const url = `${baseUrl}${path}`;
    const init: RequestInit = { method: request.method, headers, ...(body === undefined ? {} : { body }) };
    // Call the injected transport directly so a fake does not need `bit`.
    return injectedFetch === undefined ? globalThis.fetch(url, init) : injectedFetch(url, init);
  }

  async function readBody(response: Response): Promise<unknown> {
    const text = await response.text();
    if (text === "") return undefined;
    try {
      return JSON.parse(text) as unknown;
    } catch {
      return text;
    }
  }

  async function requestValue<T>(path: string, request: JsonRequest): Promise<T> {
    const response = await send(path, request);
    const body = await readBody(response);
    if (!response.ok) {
      throw new AneApiError(response.status, failureFromBody(body, response.status, response.statusText));
    }
    const envelope = expectRecord(body, path);
    if (envelope["ok"] === true) return envelope["value"] as T;
    // A 2xx response that still carries a contract failure is mapped as well.
    throw new AneApiError(response.status, failureFromBody(body, response.status, response.statusText));
  }

  async function requestWav(path: string, body: unknown): Promise<RenderedWav> {
    const response = await send(path, { method: "POST", body });
    if (!response.ok) {
      const failureBody = await readBody(response);
      throw new AneApiError(response.status, failureFromBody(failureBody, response.status, response.statusText));
    }
    const revision = revisionFromHeaders(response.headers);
    if (revision === undefined) {
      throw protocolFailure(`Successful ${path} response is missing the X-ANAE revision headers.`);
    }
    const wavSha256 = response.headers.get(WAV_SHA_HEADER) ?? "";
    if (wavSha256 === "") {
      throw protocolFailure(`Successful ${path} response is missing the ${WAV_SHA_HEADER} header.`);
    }
    const framesValue = Number(response.headers.get(FRAMES_HEADER) ?? "0");
    const wav = await response.blob();
    return { wav, revision, wavSha256, frames: Number.isFinite(framesValue) ? framesValue : 0 };
  }

  function renderOptionsBody(options: RenderOptions | undefined): Record<string, unknown> {
    const body: Record<string, unknown> = {};
    if (options === undefined) return body;
    if (options.durationSeconds !== undefined) body["durationSeconds"] = options.durationSeconds;
    if (options.sampleRate !== undefined) body["sampleRate"] = options.sampleRate;
    if (options.blockFrames !== undefined) body["blockFrames"] = options.blockFrames;
    if (options.channels !== undefined) body["channels"] = options.channels;
    if (options.seed !== undefined) body["seed"] = options.seed;
    if (options.expectedRevision !== undefined) body["expectedRevision"] = options.expectedRevision;
    return body;
  }

  function expectationsBody(expectations: HistoryExpectations): Record<string, unknown> {
  const body: Record<string, unknown> = {};
  if (expectations.expectedGraphRevision !== undefined) {
    body.expectedGraphRevision = expectations.expectedGraphRevision;
  }
  if (expectations.expectedDefinitionRevision !== undefined) {
    body.expectedDefinitionRevision = expectations.expectedDefinitionRevision;
  }
  return body;
}

function commandBody(request: ApplyCommandRequest): Record<string, unknown> {
    if (!isRecord(request) || !Array.isArray(request.operations) || request.operations.length === 0) {
      throw new TypeError("applyCommand needs a non-empty operations array.");
    }
    const body: Record<string, unknown> = { operations: request.operations };
    if (request.commandId !== undefined) body["commandId"] = request.commandId;
    if (request.expectedRevision !== undefined) body["expectedRevision"] = request.expectedRevision;
    if (request.recordHistory === false) body["recordHistory"] = false;
    return body;
  }

  function editBody(request: CommitEditRequest): Record<string, unknown> {
    if (!isRecord(request) || !Array.isArray(request.operations) || request.operations.length === 0) {
      throw new TypeError("commitEdit needs a non-empty operations array.");
    }
    const body: Record<string, unknown> = { operations: request.operations };
    if (request.editId !== undefined) body["editId"] = request.editId;
    if (request.expectedGraphRevision !== undefined) body["expectedGraphRevision"] = request.expectedGraphRevision;
    if (request.expectedDefinitionRevision !== undefined) body["expectedDefinitionRevision"] = request.expectedDefinitionRevision;
    if (request.recordHistory === false) body["recordHistory"] = false;
    return body;
  }

  function savePath(request: SaveRequest | string): string {
    const path = typeof request === "string" ? request : request.path;
    if (typeof path !== "string" || path.trim() === "") throw new TypeError("save needs a non-empty project path.");
    return path;
  }

  const AGENT_TERMINAL = new Set(["agent.completed", "agent.cancelled", "agent.failed"]);

  function profileQuery(profileId: string | undefined): string {
    if (profileId === undefined || profileId === "") return "";
    return `?profileId=${encodeURIComponent(profileId)}`;
  }

  function requireRunId(runId: string): string {
    if (typeof runId !== "string" || runId.trim() === "") throw new TypeError("agent run id must be a non-empty string.");
    return encodeURIComponent(runId);
  }

  function agentEvent(value: unknown, runId: string): AgentEvent {
    const record = expectRecord(value, "agent event");
    if (typeof record["eventId"] !== "string" || typeof record["sequence"] !== "number"
      || typeof record["type"] !== "string" || typeof record["runId"] !== "string"
      || !isRecord(record["payload"])) {
      throw protocolFailure("Malformed agent event: missing envelope fields.");
    }
    if (record["runId"] !== runId) throw protocolFailure("Agent event belongs to another run.");
    return record as unknown as AgentEvent;
  }

  /**
   * Read one SSE stream. Sequence numbers are authoritative: a duplicate, a
   * late event from a previous connection or an out-of-order frame is dropped
   * here so no UI state can be polluted twice.
   */
  async function streamAgentEvents(runId: string, options: AgentStreamOptions): Promise<void> {
    const after = Number.isFinite(options.after ?? 0) && (options.after ?? 0) > 0
      ? Math.trunc(options.after as number) : 0;
    const url = `${baseUrl}/agent/runs/${requireRunId(runId)}/events?after=${after}`;
    const init: RequestInit = {
      method: "GET",
      headers: { accept: "text/event-stream" },
      ...(options.signal === undefined ? {} : { signal: options.signal }),
    };
    const response = injectedFetch === undefined
      ? await globalThis.fetch(url, init)
      : await injectedFetch(url, init);
    if (!response.ok) {
      const body = await readBody(response);
      throw new AneApiError(response.status, failureFromBody(body, response.status, response.statusText));
    }
    if (response.body === null) throw protocolFailure("The agent event stream has no body.");
    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = "";
    let lastSequence = after;
    let finished = false;

    const handleFrame = (frame: string): void => {
      const dataLines: string[] = [];
      for (const line of frame.split("\n")) {
        if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart());
      }
      if (dataLines.length === 0) return; // comment / ping frame
      const event = agentEvent(JSON.parse(dataLines.join("\n")) as unknown, runId);
      if (event.sequence <= lastSequence) return;
      lastSequence = event.sequence;
      options.onEvent(event);
      if (AGENT_TERMINAL.has(event.type)) finished = true;
    };

    try {
      while (!finished) {
        const { value, done } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });
        for (;;) {
          const boundary = buffer.indexOf("\n\n");
          if (boundary < 0) break;
          const frame = buffer.slice(0, boundary);
          buffer = buffer.slice(boundary + 2);
          handleFrame(frame);
          if (finished) break;
        }
      }
      if (!finished && buffer.trim() !== "") handleFrame(buffer);
    } finally {
      // Do not await cancel: a server that keeps the socket open can make the
      // cancel promise wait for the peer, and the caller only needs the events.
      reader.cancel().catch(() => undefined);
    }
  }

  return {
    baseUrl,

    async health(): Promise<HealthPayload> {
      const value = await requestValue<unknown>("/healthz", { method: "GET" });
      return expectRecord(value, "health") as unknown as HealthPayload;
    },

    async modules(): Promise<readonly ModuleDefinition[]> {
      const value = await requestValue<unknown>("/modules", { method: "GET" });
      const modules = expectRecord(value, "modules")["modules"];
      return expectArray(modules, "modules") as readonly ModuleDefinition[];
    },

    async createProject(request: CreateProjectRequest = {}): Promise<ProjectSummary> {
      const body: Record<string, unknown> = {};
      if (request.graphId !== undefined) body["graphId"] = request.graphId;
      if (request.seed !== undefined) body["seed"] = request.seed;
      const value = await requestValue<unknown>("/projects", { method: "POST", body });
      return expectRecord(value, "createProject") as unknown as ProjectSummary;
    },

    async dialogOpenProject(): Promise<{ path: string | null; cancelled: boolean }> {
      const value = await requestValue<unknown>("/dialogs/open", { method: "POST", body: {} });
      return expectRecord(value, "dialogOpenProject") as unknown as {
        path: string | null;
        cancelled: boolean;
      };
    },

    async dialogSaveProject(suggestedName: string): Promise<{ path: string | null; cancelled: boolean }> {
      const value = await requestValue<unknown>("/dialogs/save", {
        method: "POST",
        body: { suggestedName },
      });
      return expectRecord(value, "dialogSaveProject") as unknown as {
        path: string | null;
        cancelled: boolean;
      };
    },

    async openProject(path: string): Promise<OpenedProject> {
      if (typeof path !== "string" || path.trim() === "") throw new TypeError("openProject needs a non-empty project path.");
      const value = await requestValue<unknown>("/projects/open", { method: "POST", body: { path } });
      return expectRecord(value, "openProject") as unknown as OpenedProject;
    },

    async listProjects(): Promise<readonly SessionSummary[]> {
      const value = await requestValue<unknown>("/projects", { method: "GET" });
      return expectArray(expectRecord(value, "listProjects")["sessions"], "listProjects") as readonly SessionSummary[];
    },

    async project(sessionId: string): Promise<ProjectInfo> {
      const value = await requestValue<unknown>(sessionPath(sessionId), { method: "GET" });
      return expectRecord(value, "project") as unknown as ProjectInfo;
    },

    async graph(sessionId: string): Promise<GraphPayload> {
      const value = await requestValue<unknown>(`${sessionPath(sessionId)}/graph`, { method: "GET" });
      const payload = expectRecord(value, "graph");
      if (!isRevision(payload["revision"])) throw protocolFailure("Malformed graph response: missing revision.");
      expectRecord(payload["graph"], "graph");
      return payload as unknown as GraphPayload;
    },

    async code(sessionId: string): Promise<CodePayload> {
      const value = await requestValue<unknown>(`${sessionPath(sessionId)}/code`, { method: "GET" });
      const payload = expectRecord(value, "code");
      if (!isRevision(payload["revision"])) throw protocolFailure("Malformed code response: missing revision.");
      if (typeof payload["source"] !== "string") throw protocolFailure("Malformed code response: missing source.");
      expectArray(payload["modules"], "code.modules");
      return payload as unknown as CodePayload;
    },

    async validateCode(sessionId: string, request: { readonly source: string }): Promise<CodeValidation> {
      if (typeof request.source !== "string") throw new TypeError("validateCode needs a source string.");
      const value = await requestValue<unknown>(`${sessionPath(sessionId)}/code/validate`, {
        method: "POST",
        body: { source: request.source },
      });
      return expectRecord(value, "validateCode") as unknown as CodeValidation;
    },

    async completeCode(sessionId: string, request: { readonly source: string; readonly offset: number }): Promise<CodeCompletion> {
      if (typeof request.source !== "string") throw new TypeError("completeCode needs a source string.");
      if (!Number.isInteger(request.offset) || request.offset < 0) throw new TypeError("completeCode needs a non-negative integer offset.");
      const value = await requestValue<unknown>(`${sessionPath(sessionId)}/code/complete`, {
        method: "POST",
        body: { source: request.source, offset: request.offset },
      });
      return expectRecord(value, "completeCode") as unknown as CodeCompletion;
    },

    async previewCode(sessionId: string, request: { readonly source: string }): Promise<CodePreview> {
      if (typeof request.source !== "string") throw new TypeError("previewCode needs a source string.");
      const value = await requestValue<unknown>(`${sessionPath(sessionId)}/code/preview`, {
        method: "POST",
        body: { source: request.source },
      });
      return expectRecord(value, "previewCode") as unknown as CodePreview;
    },

    async applyCode(sessionId: string, request: CodeApplyRequest): Promise<CodeApplyResult> {
      if (typeof request.source !== "string" || request.source.trim() === "") throw new TypeError("applyCode needs a non-empty source string.");
      const body: Record<string, unknown> = { source: request.source };
      if (request.expectedRevision !== undefined) body["expectedRevision"] = request.expectedRevision;
      if (request.commandId !== undefined) body["commandId"] = request.commandId;
      const value = await requestValue<unknown>(`${sessionPath(sessionId)}/code/apply`, { method: "POST", body });
      const payload = expectRecord(value, "applyCode");
      if (!isRevision(payload["revision"])) throw protocolFailure("Malformed applyCode response: missing revision.");
      expectRecord(payload["graph"], "applyCode.graph");
      return payload as unknown as CodeApplyResult;
    },

    async events(sessionId: string, after = 0): Promise<EventsPage> {
      const cursor = Number.isFinite(after) && after > 0 ? Math.trunc(after) : 0;
      const value = await requestValue<unknown>(`${sessionPath(sessionId)}/events?after=${cursor}`, { method: "GET" });
      const page = expectRecord(value, "events");
      expectArray(page["events"], "events");
      return page as unknown as EventsPage;
    },

    async applyCommand(sessionId: string, request: ApplyCommandRequest): Promise<CommandResult> {
      const value = await requestValue<unknown>(`${sessionPath(sessionId)}/commands`, { method: "POST", body: commandBody(request) });
      const payload = expectRecord(value, "applyCommand");
      if (!isRevision(payload["revision"])) throw protocolFailure("Malformed command response: missing revision.");
      expectRecord(payload["graph"], "applyCommand");
      return payload as unknown as CommandResult;
    },

    async commitEdit(sessionId: string, request: CommitEditRequest): Promise<CommitEditResult> {
      const value = await requestValue<unknown>(`${sessionPath(sessionId)}/edits`, { method: "POST", body: editBody(request) });
      const payload = expectRecord(value, "commitEdit");
      if (!isRevision(payload["revision"])) throw protocolFailure("Malformed edit response: missing revision.");
      return payload as unknown as CommitEditResult;
    },

    async undo(sessionId: string, expectations?: HistoryExpectations): Promise<UndoResult> {
      const value = await requestValue<unknown>(`${sessionPath(sessionId)}/undo`, {
        method: "POST",
        body: expectations === undefined ? undefined : expectationsBody(expectations),
      });
      const payload = expectRecord(value, "undo");
      if (!isRevision(payload["revision"])) throw protocolFailure("Malformed undo response: missing revision.");
      return payload as unknown as UndoResult;
    },

    async redo(sessionId: string, expectations?: HistoryExpectations): Promise<UndoResult> {
      const value = await requestValue<unknown>(`${sessionPath(sessionId)}/redo`, {
        method: "POST",
        body: expectations === undefined ? undefined : expectationsBody(expectations),
      });
      const payload = expectRecord(value, "redo");
      if (!isRevision(payload["revision"])) throw protocolFailure("Malformed redo response: missing revision.");
      return payload as unknown as UndoResult;
    },

    async history(sessionId: string): Promise<HistoryResult> {
      const value = await requestValue<unknown>(`${sessionPath(sessionId)}/history`, { method: "GET" });
      const payload = expectRecord(value, "history");
      if (typeof payload["undoDepth"] !== "number" || typeof payload["redoDepth"] !== "number") {
        throw protocolFailure("Malformed history response: missing depth fields.");
      }
      return payload as unknown as HistoryResult;
    },

    async save(sessionId: string, request: SaveRequest | string): Promise<SaveResult> {
      const value = await requestValue<unknown>(`${sessionPath(sessionId)}/save`, {
        method: "POST",
        body: { path: savePath(request) },
      });
      const payload = expectRecord(value, "save");
      if (!isRevision(payload["revision"])) throw protocolFailure("Malformed save response: missing revision.");
      return payload as unknown as SaveResult;
    },

    async renderWav(sessionId: string, options?: RenderOptions): Promise<RenderedWav> {
      return requestWav(`${sessionPath(sessionId)}/render`, renderOptionsBody(options));
    },

    async previewWav(sessionId: string, options?: PreviewOptions): Promise<RenderedWav> {
      const body: Record<string, unknown> = {};
      if (options?.durationSeconds !== undefined) body["durationSeconds"] = options.durationSeconds;
      if (options?.sampleRate !== undefined) body["sampleRate"] = options.sampleRate;
      if (options?.channels !== undefined) body["channels"] = options.channels;
      return requestWav(`${sessionPath(sessionId)}/preview`, body);
    },

    async renderMetadata(sessionId: string, options?: RenderOptions): Promise<RenderMetadata> {
      const value = await requestValue<unknown>(`${sessionPath(sessionId)}/render/metadata`, {
        method: "POST",
        body: renderOptionsBody(options),
      });
      const payload = expectRecord(value, "renderMetadata");
      if (!isRevision(payload["revision"])) throw protocolFailure("Malformed render metadata: missing revision.");
      return payload as unknown as RenderMetadata;
    },

    async analyze(sessionId: string, options?: RenderOptions): Promise<Analysis> {
      const value = await requestValue<unknown>(`${sessionPath(sessionId)}/analyze`, {
        method: "POST",
        body: renderOptionsBody(options),
      });
      const payload = expectRecord(value, "analyze");
      if (!isRevision(payload["revision"])) throw protocolFailure("Malformed analysis: missing revision.");
      return payload as unknown as Analysis;
    },

    async close(sessionId: string): Promise<CloseResult> {
      const value = await requestValue<unknown>(`${sessionPath(sessionId)}/close`, { method: "POST" });
      return expectRecord(value, "close") as unknown as CloseResult;
    },

    /* M3-01 Model Provider ---------------------------------------------- */

    async agentProviders() {
      const value = expectRecord(await requestValue<unknown>("/agent/providers", { method: "GET" }), "agentProviders");
      const providers = expectArray(value["providers"], "agentProviders.providers");
      if (typeof value["capabilityNote"] !== "string") {
        throw protocolFailure("Malformed agentProviders response: missing capabilityNote.");
      }
      return {
        providers: providers as readonly AgentProviderPreset[],
        capabilityNote: value["capabilityNote"],
      };
    },

    async agentSettings(): Promise<AgentSettingsStatus> {
      const value = expectRecord(await requestValue<unknown>("/agent/settings", { method: "GET" }), "agentSettings");
      expectArray(value["profiles"], "agentSettings.profiles");
      return value as unknown as AgentSettingsStatus;
    },

    async saveAgentProfile(request: AgentProfileInput, profileId?: string): Promise<AgentSettingsStatus> {
      const method = profileId === undefined ? "POST" : "PATCH";
      const path = profileId === undefined
        ? "/agent/settings/profiles"
        : `/agent/settings/profiles/${encodeURIComponent(profileId)}`;
      const value = expectRecord(await requestValue<unknown>(path, { method, body: request }), "saveAgentProfile");
      expectArray(value["profiles"], "saveAgentProfile.profiles");
      return value as unknown as AgentSettingsStatus;
    },

    async deleteAgentProfile(profileId: string): Promise<AgentSettingsStatus> {
      const value = expectRecord(await requestValue<unknown>(
        `/agent/settings/profiles/${encodeURIComponent(profileId)}`, { method: "DELETE" }), "deleteAgentProfile");
      expectArray(value["profiles"], "deleteAgentProfile.profiles");
      return value as unknown as AgentSettingsStatus;
    },

    async activateAgentProfile(profileId: string): Promise<AgentSettingsStatus> {
      const value = expectRecord(await requestValue<unknown>(
        "/agent/settings/active", { method: "POST", body: { profileId } }), "activateAgentProfile");
      expectArray(value["profiles"], "activateAgentProfile.profiles");
      return value as unknown as AgentSettingsStatus;
    },

    async testAgentConnection(request: AgentConnectionTestInput): Promise<AgentConnectionTestResult> {
      const value = expectRecord(await requestValue<unknown>(
        "/agent/settings/test", { method: "POST", body: request }), "testAgentConnection");
      if (typeof value["ok"] !== "boolean" || typeof value["message"] !== "string") {
        throw protocolFailure("Malformed connection test response.");
      }
      return value as unknown as AgentConnectionTestResult;
    },

    async agentModels(profileId?: string): Promise<AgentModelsResult> {
      const value = expectRecord(await requestValue<unknown>(
        `/agent/models${profileQuery(profileId)}`, { method: "GET" }), "agentModels");
      expectArray(value["models"], "agentModels.models");
      return value as unknown as AgentModelsResult;
    },

    async listAgentModelsForDraft(request: AgentConnectionTestInput): Promise<AgentModelsResult> {
      const value = expectRecord(await requestValue<unknown>(
        "/agent/models", { method: "POST", body: request }), "listAgentModelsForDraft");
      expectArray(value["models"], "listAgentModelsForDraft.models");
      return value as unknown as AgentModelsResult;
    },

    async agentCapabilities(profileId?: string): Promise<AgentCapabilities> {
      const value = expectRecord(await requestValue<unknown>(
        `/agent/capabilities${profileQuery(profileId)}`, { method: "GET" }), "agentCapabilities");
      if (typeof value["streaming"] !== "boolean") {
        throw protocolFailure("Malformed capabilities response.");
      }
      return value as unknown as AgentCapabilities;
    },

    async agentStats(): Promise<Readonly<Record<string, unknown>>> {
      return expectRecord(await requestValue<unknown>("/agent/stats", { method: "GET" }), "agentStats");
    },

    async createAgentConversation(title = ""): Promise<AgentConversation> {
      const value = expectRecord(await requestValue<unknown>(
        "/agent/conversations", { method: "POST", body: { title } }), "createAgentConversation");
      expectArray(value["messages"], "createAgentConversation.messages");
      return value as unknown as AgentConversation;
    },

    async listAgentConversations(): Promise<readonly AgentConversationSummary[]> {
      const value = expectRecord(await requestValue<unknown>(
        "/agent/conversations", { method: "GET" }), "listAgentConversations");
      return expectArray(value["conversations"], "listAgentConversations.conversations") as readonly AgentConversationSummary[];
    },

    async getAgentConversation(conversationId: string): Promise<AgentConversation> {
      const value = expectRecord(await requestValue<unknown>(
        `/agent/conversations/${encodeURIComponent(conversationId)}`, { method: "GET" }), "getAgentConversation");
      expectArray(value["messages"], "getAgentConversation.messages");
      return value as unknown as AgentConversation;
    },

    async sendAgentMessage(conversationId: string, request: AgentMessageInput): Promise<AgentRunStart> {
      if (typeof request.text !== "string" || request.text.trim() === "") {
        throw new TypeError("sendAgentMessage needs non-empty text.");
      }
      const value = expectRecord(await requestValue<unknown>(
        `/agent/conversations/${encodeURIComponent(conversationId)}/messages`,
        { method: "POST", body: request }), "sendAgentMessage");
      if (typeof value["runId"] !== "string" || typeof value["conversationId"] !== "string") {
        throw protocolFailure("Malformed sendAgentMessage response: missing runId.");
      }
      return value as unknown as AgentRunStart;
    },

    async cancelAgentRun(runId: string): Promise<{ readonly runId: string; readonly status: string; readonly cancelled: boolean }> {
      const value = expectRecord(await requestValue<unknown>(
        `/agent/runs/${requireRunId(runId)}/cancel`, { method: "POST" }), "cancelAgentRun");
      return value as unknown as { readonly runId: string; readonly status: string; readonly cancelled: boolean };
    },

    async agentRunSnapshot(runId: string): Promise<AgentRunSnapshot> {
      const value = expectRecord(await requestValue<unknown>(
        `/agent/runs/${requireRunId(runId)}`, { method: "GET" }), "agentRunSnapshot");
      expectArray(value["events"], "agentRunSnapshot.events");
      return value as unknown as AgentRunSnapshot;
    },

    streamAgentRun(runId: string, options: AgentStreamOptions): Promise<void> {
      return streamAgentEvents(runId, options);
    },

    async projectHistory(sessionId: string): Promise<ProjectHistorySnapshot> {
      const value = expectRecord(await requestValue<unknown>(
        `/projects/${encodeURIComponent(sessionId)}/project-history?t=${Date.now()}`, { method: "GET" }),
        "projectHistory");
      expectRecord(value["bundle"], "projectHistory.bundle");
      expectRecord(value["status"], "projectHistory.status");
      return value as unknown as ProjectHistorySnapshot;
    },

    async saveProjectHistory(sessionId: string,
                             bundle: ProjectHistoryBundle,
                             expected: ProjectHistoryExpectation = {}): Promise<ProjectHistorySaved> {
      const body: Record<string, unknown> = { bundle };
      if (expected.expectedVersionId !== undefined) {
        body["expectedVersionId"] = expected.expectedVersionId;
      }
      if (expected.expectedSavedAt !== undefined) {
        body["expectedSavedAt"] = expected.expectedSavedAt;
      }
      const value = expectRecord(await requestValue<unknown>(
        `/projects/${encodeURIComponent(sessionId)}/project-history`,
        { method: "PUT", body }),
        "saveProjectHistory");
      return value as unknown as ProjectHistorySaved;
    },

    async clearProjectHistory(sessionId: string): Promise<{ readonly removed: boolean }> {
      const value = expectRecord(await requestValue<unknown>(
        `/projects/${encodeURIComponent(sessionId)}/project-history`, { method: "DELETE" }),
        "clearProjectHistory");
      return value as unknown as { readonly removed: boolean };
    },

    async importAgentConversation(payload: {
      readonly id?: string;
      readonly title?: string;
      readonly createdAt?: string;
      readonly updatedAt?: string;
      readonly messages: readonly ProjectHistoryMessage[];
    }): Promise<AgentConversation> {
      const value = expectRecord(await requestValue<unknown>(
        "/agent/conversations/import", { method: "POST", body: payload }),
        "importAgentConversation");
      expectArray(value["messages"], "importAgentConversation.messages");
      return value as unknown as AgentConversation;
    },

    async createSoundDraft(sessionId: string, request: {
      readonly instruction: string;
      readonly conversationId?: string;
      readonly profileId?: string;
      readonly expectedGraphRevision?: number;
    }): Promise<AgentDraftCreated> {
      if (typeof request.instruction !== "string" || request.instruction.trim() === "") {
        throw new TypeError("createSoundDraft needs a non-empty instruction.");
      }
      const value = expectRecord(await requestValue<unknown>(
        `/projects/${encodeURIComponent(sessionId)}/agent/draft`,
        { method: "POST", body: request }), "createSoundDraft");
      expectRecord(value["draft"], "createSoundDraft.draft");
      return value as unknown as AgentDraftCreated;
    },

    async routeAgentMessage(sessionId: string, request: {
      readonly text: string;
      readonly conversationId?: string;
    }): Promise<AgentRouteResult> {
      if (typeof request.text !== "string" || request.text.trim() === "") {
        throw new TypeError("routeAgentMessage needs non-empty text.");
      }
      const value = expectRecord(await requestValue<unknown>(
        `/projects/${encodeURIComponent(sessionId)}/agent/route`,
        { method: "POST", body: request }), "routeAgentMessage");
      const action = value["action"];
      if (action !== "chat" && action !== "project" && action !== "draft") {
        throw protocolFailure("Malformed route response: unknown action.");
      }
      return value as unknown as AgentRouteResult;
    },

    async startSoundDraftTask(sessionId: string, request: {
      readonly instruction: string;
      readonly conversationId?: string;
      readonly profileId?: string;
      readonly expectedGraphRevision?: number;
      readonly repairDiagnostics?: readonly Readonly<Record<string, unknown>>[];
      readonly repairOperations?: readonly Readonly<Record<string, unknown>>[];
    }): Promise<AgentDraftTaskStart> {
      if (typeof request.instruction !== "string" || request.instruction.trim() === "") {
        throw new TypeError("startSoundDraftTask needs a non-empty instruction.");
      }
      const value = expectRecord(await requestValue<unknown>(
        `/projects/${encodeURIComponent(sessionId)}/agent/draft/tasks`,
        { method: "POST", body: request }), "startSoundDraftTask");
      if (typeof value["taskId"] !== "string" || typeof value["conversationId"] !== "string") {
        throw protocolFailure("Malformed draft task response.");
      }
      return value as unknown as AgentDraftTaskStart;
    },

    async streamSoundDraftTask(taskId: string, sessionId: string, options: {
      readonly after?: number;
      readonly signal?: AbortSignal;
      readonly onEvent: (event: AgentDraftTaskEvent) => void;
    }): Promise<void> {
      const after = options.after ?? 0;
      const response = await fetch(
        `${baseUrl}/projects/${encodeURIComponent(sessionId)}/agent/draft/tasks/`
        + `${encodeURIComponent(taskId)}/events?after=${after}`,
        { headers: { Accept: "text/event-stream" }, ...(options.signal ? { signal: options.signal } : {}) });
      if (!response.ok) throw new Error(`draft task stream failed: HTTP ${response.status}`);
      if (response.body === null) return;
      const reader = response.body.getReader();
      const decoder = new TextDecoder();
      let buffer = "";
      let finished = false;
      const handleFrame = (frame: string): void => {
        const data = frame.split("\n")
          .filter((line) => line.startsWith("data:"))
          .map((line) => line.slice(5).trimStart())
          .join("\n");
        if (data === "") return;
        const event = JSON.parse(data) as AgentDraftTaskEvent;
        if (event.sequence <= after) return;
        options.onEvent(event);
        if (["draft.completed", "draft.failed", "draft.cancelled"].includes(event.type)) {
          finished = true;
        }
      };
      try {
        while (!finished) {
          const { value, done } = await reader.read();
          if (done) break;
          buffer += decoder.decode(value, { stream: true });
          for (;;) {
            const boundary = buffer.indexOf("\n\n");
            if (boundary < 0) break;
            const frame = buffer.slice(0, boundary);
            buffer = buffer.slice(boundary + 2);
            handleFrame(frame);
            if (finished) break;
          }
        }
        if (!finished && buffer.trim() !== "") handleFrame(buffer);
      } finally {
        reader.cancel().catch(() => undefined);
      }
    },

    async cancelSoundDraftTask(sessionId: string, taskId: string): Promise<{ readonly taskId: string; readonly cancelled: boolean }> {
      const value = expectRecord(await requestValue<unknown>(
        `/projects/${encodeURIComponent(sessionId)}/agent/draft/tasks/${encodeURIComponent(taskId)}/cancel`,
        { method: "POST" }), "cancelSoundDraftTask");
      return value as unknown as { readonly taskId: string; readonly cancelled: boolean };
    },

    async applySoundDraft(sessionId: string, draftId: string,
                          request: { readonly expectedGraphRevision?: number } = {}): Promise<AgentDraftApplied> {
      const value = expectRecord(await requestValue<unknown>(
        `/projects/${encodeURIComponent(sessionId)}/agent/drafts/${encodeURIComponent(draftId)}/apply`,
        { method: "POST", body: request }), "applySoundDraft");
      return value as unknown as AgentDraftApplied;
    },

    async previewSoundDraft(sessionId: string, draftId: string,
                            options: { readonly durationSeconds?: number;
                                       readonly sampleRate?: number;
                                       readonly channels?: number;
                                       readonly side?: "base" | "candidate" } = {}): Promise<RenderedWav> {
      const body: Record<string, unknown> = {};
      if (options.durationSeconds !== undefined) body["durationSeconds"] = options.durationSeconds;
      if (options.sampleRate !== undefined) body["sampleRate"] = options.sampleRate;
      if (options.channels !== undefined) body["channels"] = options.channels;
      if (options.side !== undefined) body["side"] = options.side;
      return requestWav(
        `/projects/${encodeURIComponent(sessionId)}/agent/drafts/${encodeURIComponent(draftId)}/preview`,
        body);
    },

    async discardSoundDraft(sessionId: string, draftId: string): Promise<{ readonly draftId: string; readonly status: string }> {
      const value = expectRecord(await requestValue<unknown>(
        `/projects/${encodeURIComponent(sessionId)}/agent/drafts/${encodeURIComponent(draftId)}`,
        { method: "DELETE" }), "discardSoundDraft");
      return value as unknown as { readonly draftId: string; readonly status: string };
    },

    /* M3-04 SoundPlan v1 ------------------------------------------------ */

    async listAgentPlans(sessionId: string): Promise<AgentPlanSummary[]> {
      const value = expectRecord(await requestValue<unknown>(
        `/projects/${encodeURIComponent(sessionId)}/agent/plans`, { method: "GET" }),
        "listAgentPlans");
      return expectArray(value["plans"], "listAgentPlans.plans") as unknown as AgentPlanSummary[];
    },

    async getAgentPlan(sessionId: string, planId: string): Promise<{ plan: SoundPlan }> {
      if (typeof planId !== "string" || planId.trim() === "") {
        throw new TypeError("getAgentPlan needs a non-empty plan id.");
      }
      const value = expectRecord(await requestValue<unknown>(
        `/projects/${encodeURIComponent(sessionId)}/agent/plans/${encodeURIComponent(planId)}`,
        { method: "GET" }), "getAgentPlan");
      expectRecord(value["plan"], "getAgentPlan.plan");
      return value as unknown as { plan: SoundPlan };
    },

    /* M3-05 Iterative Editing ------------------------------------------- */

    async listAgentEdits(sessionId: string): Promise<readonly ProjectHistoryEditRecord[]> {
      const value = expectRecord(await requestValue<unknown>(
        `/projects/${encodeURIComponent(sessionId)}/agent/edits`, { method: "GET" }),
        "listAgentEdits");
      return expectArray(value["edits"], "listAgentEdits.edits") as unknown as
        readonly ProjectHistoryEditRecord[];
    },

    async getAgentEdit(sessionId: string, editId: string): Promise<{ edit: ProjectHistoryEditRecord }> {
      if (typeof editId !== "string" || editId.trim() === "") {
        throw new TypeError("getAgentEdit needs a non-empty edit id.");
      }
      const value = expectRecord(await requestValue<unknown>(
        `/projects/${encodeURIComponent(sessionId)}/agent/edits/${encodeURIComponent(editId)}`,
        { method: "GET" }), "getAgentEdit");
      expectRecord(value["edit"], "getAgentEdit.edit");
      return value as unknown as { edit: ProjectHistoryEditRecord };
    },
  };
}
