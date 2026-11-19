export type StageName =
  | 'transcribe'
  | 'findcall'
  | 'gaps'
  | 'draft'
  | 'align'
  | 'recover'
  | 'speakers'
  | 'build';

export type GainMode = 'none' | 'agc' | 'x8';

export type ReviewRole = 'Admin' | 'Scopist' | 'Verifier' | 'Proofreader' | 'Reporter';

export type ItemKind = 'record' | 'inaudible' | 'gap' | 'speaker' | 'name';

export interface HealthResponse {
  engine: string;
  location: string;
  hosted_models: boolean;
  pipeline_python_ok: boolean;
  crp_ok: boolean;
  running: { job_id?: string; stage?: string; run_id?: string; label?: string } | null;
  queued: number;
}

export interface ItemCounts {
  inaudible: number;
  gaps: number;
  speakers: number;
  names: number;
  record: number;
  checks_blocking: number;
  checks_advisory: number;
}

export interface StageRow {
  stage: StageName;
  label: string;
  status:
    | 'not_started'
    | 'queued'
    | 'running'
    | 'done'
    | 'failed'
    | 'interrupted'
    | 'cancelled'
    | string;
  run_id?: string;
  started_at?: string;
  finished_at?: string;
  exit_code?: number;
  progress?: {
    done?: number;
    total?: number;
    unit?: string;
    window_s?: number;
    ts?: number;
    message?: string;
  };
  eta_s?: number | null;
  args?: string[];
  who?: string;
  error?: string;
  error_tail?: string[];
  /** One plain sentence about why the step failed. The full traceback is only in the step's log (error_log). */
  error_summary?: string;
  error_log?: string;
  /** One plain line when the step was run again or fell back (smaller model, Word file only). */
  attention?: string;
  retried?: boolean;
  degraded?: { what: string; note: string };
  detail?: string;
  ready?: boolean;
  blocked_reason?: string;
  is_next?: boolean;
  stale?: boolean;
}

export interface RunRow {
  run_id: string;
  stage: StageName | string;
  status: string;
  who?: string;
  queued_at?: string;
  started_at?: string;
  finished_at?: string;
  exit_code?: number;
  args?: string[];
  command?: string[];
}

export type GateState = 'passed' | 'flagged' | 'failed' | 'stale';

export interface GateRow {
  id: string;
  label: string;
  state?: GateState;
  ok: boolean;
  clear?: boolean;
  overridable?: boolean;
  overridden?: {
    by: string;
    reason: string;
    at: string;
    state: string;
  } | null;
  detail: string;
  pending?: number;
  stage?: string | null;
}

export interface GateResponse {
  rows: GateRow[];
  ready: boolean;
  met: number;
  of: number;
  counts?: {
    passed: number;
    flagged: number;
    failed: number;
    stale: number;
    overridden?: number;
  };
  overrides?: {
    enabled: boolean;
    eligible: string[];
    min_reason: number;
  };
  jurisdiction?: FormatJurisdictionId;
  proceeding_type?: ProceedingTypeId;
}

export interface VersionRow {
  version: number;
  built_at?: string;
  who?: string;
  pages?: number;
  docx?: string;
  pdf?: string | null;
  blocking?: number;
  advisory?: number;
  stale?: boolean;
  /** Set when the PDF could not be made and only the Word file exists for this copy. */
  degraded?: { what: string; note: string };
}

export interface ChainStatus {
  state: 'off' | 'running' | 'halted' | 'waiting_record' | 'attention' | 'review' | 'complete' | 'idle';
  stage?: string | null;
  message?: string;
  action?: 'resume' | 'redraft' | 'run_by_hand' | 'needs_you' | 'confirm_record' | 'review' | 'refresh' | null;
  next?: string | null;
  /** Labels of finished steps that went out of date (after edits or a record change); they are not re-run by
   *  themselves, a person brings them up to date with one click. */
  stale?: string[];
  stale_stages?: string[];
}

export type FormatJurisdictionId =
  | 'texas_ufm'
  | 'federal_jcus'
  | 'california_crc'
  | 'general_other';

export type ProceedingTypeId =
  | 'court_hearing'
  | 'oral_deposition'
  | 'euo'
  | 'arbitration_admin'
  | 'recorded_media';

export interface JobSummary {
  job_id: string;
  /** The unattended chain's state (E-3), for the Jobs screen. */
  chain?: ChainStatus;
  job_path?: string;
  case: string;
  title?: string;
  date?: string;
  hearing_date?: string;
  cause?: string;
  judge?: string;
  jurisdiction?: FormatJurisdictionId;
  proceeding_type?: ProceedingTypeId;
  margin_timestamps?: boolean;
  text_only_mode?: boolean;
  audio: string | null;
  audio_exists?: boolean;
  duration_s?: number | null;
  body_minutes: number | [number, number] | number[] | null;
  record: { start: number | null; end: number | null };
  details?: Record<string, unknown>;
  record_confirmed: boolean;
  stages: StageRow[];
  open_items: ItemCounts;
  pages: {
    total: number | null;
    first_body: number | null;
    last_body: number | null;
  } | null;
  versions?: VersionRow[];
  latest_version?: number | null;
  alignment: 'current' | 'stale' | 'none';
  gate?: GateResponse;
  delivered?: {
    at?: string;
    by?: string;
    to?: string;
    version?: number;
    files?: string[];
  } | null;
  workflow_status?:
    | 'draft'
    | 'processing'
    | 'ready_for_editing'
    | 'ready_for_proofreading'
    | 'delivered';
  has_transcript?: boolean;
  speaker_roster?: {
    labels: Record<string, string>;
    names: Record<string, string>;
  };
}

export interface PageLine {
  n: number;
  text: string;
  src: string | null;
  start: number | null;
  end: number | null;
  conf: string | null;
  items: string[];
}

export interface TranscriptPage {
  page: number;
  lines: PageLine[];
}

export interface PagesResponse {
  pages: TranscriptPage[];
  first_body_page: number;
  last_body_page: number;
  total_pages: number;
  width: number;
  lines_per_page: number;
  alignment: 'current' | 'stale' | 'none';
  empty_transcript?: boolean;
  margin_timestamps?: boolean;
  jurisdiction?: {
    id: FormatJurisdictionId;
    label: string;
    lines_per_page: number;
    width: number;
    border: 'box_4sided' | 'double_left_single_right' | 'vertical_margins';
    qa_periods: boolean;
    page_number_pos: string;
  };
  proceeding_type?: {
    id: ProceedingTypeId;
    label: string;
    allow_qa: boolean;
    body_opening: string;
  };
}

export interface SourceLine {
  id: string;
  file: string;
  line: number;
  code: string;
  text: string;
  raw: string;
  page_line: string | null;
}

export interface LinesResponse {
  lines: SourceLine[];
  alignment: 'current' | 'stale' | 'none';
}

export interface ReviewItem {
  id: string;
  kind: ItemKind;
  subkind?: string;
  status: 'pending' | 'accepted' | 'rejected' | 'edited' | 'kept' | 'dropped' | 'superseded' | string;
  summary: string;
  line_id: string | null;
  line_raw?: string | null;
  page_line: string | null;
  start: number | null;
  end: number | null;
  clip?: [number, number] | null;
  found?: string;
  current?: string;
  suggested?: string | null;
  suggested_name?: string | null;
  conf?: string | number | null;
  strong?: boolean;
  proposal?: Record<string, unknown> | null;
  evidence?: Record<string, unknown> | null;
  /** M-7: one plain sentence about the recording a person must act on (record items: case called twice, ...). */
  notice?: string | null;
  decided_at?: string | null;
  decided_by?: string | null;
  decision?: Record<string, unknown> | null;
}

export interface CheckItem {
  id?: string;
  kind?: string;
  severity?: 'blocking' | 'advisory' | string;
  blocking?: boolean;
  page_line?: string | null;
  line_id?: string | null;
  message: string;
  code?: string;
}

export interface ItemsResponse {
  items: ReviewItem[];
  counters: Record<string, unknown>;
  checks: CheckItem[];
  speaker_meta: {
    thresholds?: Record<string, unknown>;
    prints?: Record<string, unknown>;
    self_test?: Record<string, unknown>;
  } | null;
  counts: ItemCounts;
}

export interface AuditEntry {
  ts: string;
  job_id: string;
  action: string;
  reviewer: string;
  item_id: string | null;
  line_id: string | null;
  before: unknown;
  after: unknown;
  evidence: unknown;
  input_sha256: string | null;
  tool_version: string;
  [k: string]: unknown;
}

export interface IndexWitness {
  key: string;
  first: string;
  last?: string;
}

export interface IndexExhibit {
  desc: string;
  mark?: string;
  nums?: (string | number)[];
}

export interface IndexSpec {
  vol: string;
  date: string;
  witnesses: IndexWitness[];
  items_before: [string, string][];
  items: [string, string][];
  state: IndexExhibit[];
  def: IndexExhibit[];
}

export interface IndexResponse {
  spec: IndexSpec;
  validation: {
    problems: string[];
    anchors: { witnesses: string[]; marks: string[]; headings: string[] };
    chrono_lines: number;
  };
  anchors: { witnesses: string[]; marks: string[]; headings: string[] };
  pages_found: {
    witnesses: Record<string, unknown>;
    marks: Record<string, unknown>;
    exhibits: Record<string, unknown>;
    def_exhibits: Record<string, unknown>;
  };
}

export interface StateAttorney {
  name: string;
  sbot?: string;
}

export interface FrontMatterFields {
  jurisdiction?: FormatJurisdictionId;
  proceeding_type?: ProceedingTypeId;
  margin_timestamps?: boolean;
  witness_name?: string;
  claim_no?: string;
  policy_no?: string;
  date_of_loss?: string;
  docket_no?: string;
  incident_no?: string;
  source_device?: string;
  cause: string;
  volume: string;
  court_number: string;
  county: string;
  city: string;
  zip: string;
  defendant: string;
  hearing_title: string;
  hearing_date: string;
  judge: string;
  state: {
    attorneys: StateAttorney[] | string;
    title: string;
    office: string;
    address: string;
    city_state_zip: string;
    phone: string;
  };
  defense: {
    name: string;
    sbot: string;
    address: string;
    suite: string;
    city_state_zip: string;
    phone: string;
  };
  also_present: string[] | string;
  cert: {
    date: string;
    amount: string | number;
    paid_by: string;
  };
}

export interface ReporterProfile {
  full_name: string;
  short_name: string;
  csr: string;
  expires: string;
  title: string;
}

export interface FrontMatterProblem {
  field?: string;
  slot?: number;
  message: string;
  text?: string;
}

export interface FrontMatterPreviewResponse {
  front: Record<string, string> | string[];
  cert: Record<string, string> | string[];
  problems: Array<FrontMatterProblem | string>;
  front_pages?: Array<{ label: string; page?: number; lines: string[] }>;
  ending_pages?: Array<{ label: string; lines: string[] }>;
}

/** One name on a job's expected-names list (E-2). */
export interface ExpectedNameEntry {
  id: string;
  name: string;
  variants: string[];
  sources: string[];
  role: string;
  pinned: boolean;
  origin: 'auto' | 'reporter';
  rank: number;
  /** True when the name falls below the cut line and is not sent to the recognizer. */
  below_line: boolean;
  /** Plain words on why the name is on the list and where it ranks. */
  reason: string;
}

export interface ExpectedNamesResponse {
  entries: ExpectedNameEntry[];
  prompt: {
    text: string | null;
    sent: string;
    tokens: number | null;
    base_tokens: number | null;
    limit: number | null;
    included: number | null;
    total: number | null;
    cut_index: number | null;
    over_budget: boolean | null;
    prompt_off: boolean;
    how?: string;
  };
  confirmed: boolean;
  confirmed_by?: string | null;
  manual_order: boolean;
  changed_since_transcription: boolean;
  transcribed_with_a_prompt: boolean;
  /** Names the first pass wrote two ways: offered, never added without a person. */
  suggestions: Array<{ spellings: string[]; counts: number[] }>;
  warning: string | null;
  /** E-7: what the name check at the audio found last time it ran. */
  audio_check?: {
    occurrences: number;
    verified: number;
    proposed: number;
    doubted: number;
    unconfirmed?: number;
    skipped?: number;
    capped?: boolean;
    note?: string;
  } | null;
}

export interface InboxEvent {
  at: string;
  status: 'imported' | 'ignored' | 'failed' | 'duplicate' | 'held';
  file: string;
  message: string;
  job_id?: string | null;
}

export interface InboxStatus {
  enabled: boolean;
  folder: string;
  folder_exists: boolean;
  move_processed: boolean;
  watching: boolean;
  scanning: boolean;
  last_scan_at: string | null;
  waiting: number;
  error: string | null;
  recent: InboxEvent[];
}

export interface WorkspaceConfig {
  default_rate_per_page: number;
  human_finishing_rate: number;
  rush_multiplier: number;
  net_days: number;
  default_whisper_model: string;
  delivery_dir?: string;
  jobs_root?: string;
  ai_assist: {
    mode: string;
    provider: string;
    endpoint: string;
    model: string;
    external_api_configured: boolean;
    note: string;
  };
}

export interface TeamMember {
  id: string;
  name: string;
  email: string;
  phone?: string;
  provider?: 'google' | 'microsoft' | 'email';
  credit_balance?: number;
  referral_code?: string;
  referred_by?: string;
  referral_count?: number;
  referral_credits?: number;
  role: ReviewRole;
  active: boolean;
  csr?: string;
  expires?: string;
  short_name?: string;
  title?: string;
  pin?: string;
  license_key?: string;
  last_used_at?: string;
  created_at?: string;
}

export interface CaseGlossaryEntry {
  term: string;
  preferred?: string;
  category?: string;
  notes?: string;
}

export interface CaseSpeakerEntry {
  code: string;
  label: string;
  name?: string;
  role?: string;
}

export interface CaseRecord {
  id: string;
  title: string;
  cause: string;
  court?: string;
  judge?: string;
  notes?: string;
  glossary: CaseGlossaryEntry[];
  speakers: CaseSpeakerEntry[];
  derived?: boolean;
  jobs?: Array<{ job_id: string; case: string; hearing_date: string; status: string }>;
}

export interface CommentEntry {
  id: string;
  text: string;
  page_line: string | null;
  role: string;
  author: string;
  ts: string;
}

export interface PortalPayload {
  job: JobSummary;
  comments: CommentEntry[];
  review_notes: string;
  ai_mode: WorkspaceConfig['ai_assist'];
}

export interface EngineEvent {
  type: string;
  job_id?: string;
  stage?: string;
  run_id?: string;
  item_id?: string;
  [k: string]: unknown;
}

export type CardBrand = 'Visa' | 'Mastercard' | 'Amex' | 'Discover' | 'Card';

export interface SavedCard {
  id: string;
  brand: CardBrand;
  last4: string;
  exp_month: number;
  exp_year: number;
  cardholder: string;
  billing_zip: string;
  is_default: boolean;
}

export type WalletTxType = 'promo' | 'referral' | 'topup' | 'auto_reload' | 'charge' | 'refund';

export interface WalletTransaction {
  id: string;
  ts: string;
  type: WalletTxType;
  amount: number;
  balance_after: number;
  description: string;
  descriptor?: string;
  card_label?: string;
  idempotency_key?: string;
  status: 'succeeded' | 'declined' | 'pending_3ds' | 'refunded';
}

export interface AccountWallet {
  balance: number;
  auto_reload_enabled: boolean;
  auto_reload_threshold: number;
  auto_reload_amount: number;
  cards: SavedCard[];
  transactions: WalletTransaction[];
}

export interface DeviceRegistrationRecord {
  account_id: string;
  phone_digits: string;
  email: string;
  registered_at: string;
  referral_code: string;
}

export interface DeviceSecurityState {
  device_id: string;
  registrations: DeviceRegistrationRecord[];
  fraud_flagged: boolean;
  fraud_reason?: string;
}

export type TrustLevel = 'unverified' | 'stage_1_email_phone' | 'stage_2_card';
export type ProcessingEngineMode = 'local' | 'cloud';

export interface CloudWalletBalance {
  promo_cents: number;
  promo_expires_at: string | null;
  paid_cents: number;
  balance_cents: number;
  held_cents: number;
  available_cents: number;
  trust_level?: TrustLevel;
  referral_code?: string;
  payment_methods?: Array<{
    id: string;
    brand: string;
    last4: string;
    exp_month: number;
    exp_year: number;
    funding: string;
    is_default: boolean;
  }>;
}

export interface CloudWalletTx {
  id: string;
  amount_cents: number;
  promo_delta_cents: number;
  paid_delta_cents: number;
  type: string;
  idempotency_key: string;
  reference_id: string;
  reason_code: string;
  created_at: string;
}

export interface CloudAuthUser {
  id: string;
  display_name: string;
  email_domain: string;
  trust_level: TrustLevel;
  referral_code: string;
  phone_carrier_type: string;
  phone_risk_flag: boolean;
  risk_score: number;
}

export interface CloudAuthResponse {
  access_token: string;
  token_type: string;
  user: CloudAuthUser;
  wallet: CloudWalletBalance;
  device_promo_eligible: boolean;
}

export interface CloudVerifyStage1Response {
  trust_level: TrustLevel;
  promo_granted: boolean;
  granted_cents: number;
  promo_reason: string;
  phone_carrier_type: string;
  phone_risk_flag: boolean;
  wallet: CloudWalletBalance;
}

export interface CloudVerifyCardResponse {
  trust_level: TrustLevel;
  promo_granted: boolean;
  granted_cents: number;
  promo_reason: string;
  referral_payout_triggered: boolean;
  payment_method_id: string;
  brand: string;
  last4: string;
  funding: string;
  wallet: CloudWalletBalance;
}

export interface CloudReserveResponse {
  job_token: string;
  reserved_cents: number;
  expires_at: string;
  status: string;
  wallet: CloudWalletBalance;
}

export interface CloudSubmitResponse {
  job_token: string;
  status: string;
  measured_duration_s: number;
  reserved_cents: number;
  asr_job_id: string;
  transcript_preview: string;
  wallet: CloudWalletBalance;
}

export interface CloudSettleResponse {
  job_token: string;
  status: string;
  settled_cents: number;
  promo_deducted_cents: number;
  paid_deducted_cents: number;
  released_surplus_cents: number;
  wallet: CloudWalletBalance;
}
