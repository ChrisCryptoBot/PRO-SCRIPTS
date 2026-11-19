import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Play,
  Maximize2,
  Minimize2,
  PanelLeftOpen,
  PanelRightClose,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  ChevronUp,
  RefreshCw,
  Check,
  X,
  Edit3,
  AlertTriangle,
  Scissors,
  GitMerge,
  Users,
  Download,
  Keyboard,
  Pin,
  Undo2,
  Redo2,
} from 'lucide-react';
import { api, ApiError } from '../../api/client';
import type {
  ChainStatus,
  GainMode,
  GateResponse,
  ItemKind,
  ItemsResponse,
  JobSummary,
  PageLine,
  PagesResponse,
  ReviewItem,
  SourceLine,
  StageName,
  StageRow,
} from '../../api/types';
import {
  RULER_ONES,
  RULER_TENS,
  extractRecordBounds,
  formatDurationMin,
  mmss,
  wrapRecordText,
} from '../../lib/ufmWrap';
import { AudioDock, type TimelineTick } from '../AudioDock';
import { Dialog } from '../Dialog';
import { InfoPopover } from '../InfoPopover';
import { ProScriptsLogo } from '../ProScriptsLogo';
import { StatusLabel } from '../StatusLabel';
import { AuditLogTab } from './AuditLogTab';
import { ChecksGateTab } from './ChecksGateTab';
import { FrontMatterTab } from './FrontMatterTab';
import { IndexBuilderTab } from './IndexBuilderTab';
import { SpeakerPicker, useRoster } from './SpeakerPicker';
import { DraftIndicator, useEditDraft } from '../../lib/useEditDraft';
import { ExpectedNamesPanel } from './ExpectedNamesPanel';

interface UndoEntry {
  description: string;
  undo: () => Promise<void>;
  redo: () => Promise<void>;
}

type WsSubTab = 'transcript' | 'front' | 'index' | 'checks' | 'audit';
type QueueFilter = 'open' | 'inaudible' | 'gap' | 'speaker' | 'name' | 'record' | 'decided';

interface PhaseGroup {
  id: string;
  label: string;
  stages: StageName[];
}

const PHASE_GROUPS: PhaseGroup[] = [
  { id: 'ingest', label: '1. Ingest & Transcribe', stages: ['transcribe'] },
  { id: 'locate', label: '2. Record, draft & align', stages: ['findcall', 'gaps', 'draft', 'align'] },
  { id: 'recover', label: '3. Recover & Speakers', stages: ['recover', 'speakers'] },
  { id: 'build', label: '4. Build & Deliver', stages: ['build'] },
];

const TAG_ABBR: Record<ItemKind, string> = {
  inaudible: 'UNCLEAR',
  gap: 'SKIPPED',
  speaker: 'SPEAKER',
  name: 'SPELLING',
  record: 'START/END',
};

const KIND_HUMAN_TITLE: Record<ItemKind, string> = {
  inaudible: 'Unclear Word or Phrase',
  gap: 'Possible Skipped Audio',
  speaker: 'Speaker Name Check',
  name: 'Name Spelling Check',
  record: 'On-Record Start & End Time',
};

const AUDIO_GATED_KINDS = new Set<ItemKind>(['inaudible', 'gap', 'speaker', 'name']);

function statusDotColor(status: string): string {
  if (status === 'done') return 'var(--color-text)';
  if (status === 'running' || status === 'queued') return 'var(--color-accent)';
  if (status === 'failed' || status === 'interrupted') return 'var(--color-accent-700)';
  return 'var(--color-neutral-400)';
}

function humanTurnLabel(lineId: string): string {
  const m = /:(\d+)$/.exec(lineId);
  if (m) return `Transcript Line #${m[1]}`;
  return lineId.replace(/^.*[\\/]/, '');
}

function humanStatusWord(status: string): string {
  if (status === 'pending') return 'Pending';
  if (status === 'accepted') return 'Accepted';
  if (status === 'edited') return 'Edited';
  if (status === 'kept') return 'Kept original';
  if (status === 'rejected') return 'Rejected';
  return status;
}

function parseTimecodeSec(raw: string): number | null {
  const s = raw.trim();
  if (!s) return null;
  if (/^\d+(\.\d+)?$/.test(s)) {
    const v = Number(s);
    return Number.isFinite(v) && v >= 0 ? v : null;
  }
  const parts = s.split(':').map((p) => p.trim());
  if (parts.length === 2 || parts.length === 3) {
    if (parts.some((p) => !/^\d+(\.\d+)?$/.test(p))) return null;
    const nums = parts.map(Number);
    if (parts.length === 2) {
      if (nums[1] >= 60) return null;
      return nums[0] * 60 + nums[1];
    }
    if (nums[1] >= 60 || nums[2] >= 60) return null;
    return nums[0] * 3600 + nums[1] * 60 + nums[2];
  }
  return null;
}

function humanItemSummary(
  item: ReviewItem,
  activeStart?: number | null,
  activeEnd?: number | null
): string {
  if (item.kind === 'record') {
    const s = activeStart ?? (item.proposal?.start != null ? Number(item.proposal.start) : null);
    const e = activeEnd !== undefined ? activeEnd : (item.proposal?.end != null ? Number(item.proposal.end) : null);
    if (s != null) {
      return `Record bounds · ${mmss(s)}${e != null ? ` – ${mmss(e)}` : ''}`;
    }
  }
  return item.summary;
}

function stageStatusInfo(
  status: string,
  isStale = false
): { label: string; tone: 'success' | 'warning' | 'info' | 'danger' | 'neutral' } {
  if (status === 'running' || status === 'queued') return { label: 'Running', tone: 'info' };
  if (status === 'failed' || status === 'interrupted') return { label: 'Failed', tone: 'danger' };
  if (status === 'done') {
    return isStale ? { label: 'Stale', tone: 'warning' } : { label: 'Complete', tone: 'success' };
  }
  return { label: 'Not run', tone: 'neutral' };
}

function stageRunTooltip(stage: StageName, isDone: boolean): string {
  const action = isDone ? 'Re-run' : 'Run';
  switch (stage) {
    case 'transcribe':
      return `${action} local speech transcription without modifying your edited part files`;
    case 'findcall':
      return `${action} record start/end detection`;
    case 'gaps':
      return `${action} skipped-speech sweep without overwriting manual transcript edits`;
    case 'draft':
      return isDone
        ? 'Re-generate first draft from ASR (prompts for confirmation; does not run until confirmed)'
        : 'Generate initial speaker-labeled part files from transcription';
    case 'align':
      return `${action} audio-to-line timestamp syncing without overwriting text edits`;
    case 'recover':
      return `${action} local multi-pass recovery on (inaudible) spots`;
    case 'speakers':
      return `${action} speaker voice-print suggestions (never overwrites your manual labels)`;
    case 'build':
      return 'Build fresh Word (.docx) & PDF files from your current edited transcript';
    default:
      return `${action} ${stage}`;
  }
}

interface WorkspaceScreenProps {
  jobId: string;
  initialSubTab?: WsSubTab;
  initialQueueFilter?: QueueFilter;
  onBackToJobs: () => void;
  onGoDeliver?: (jobId: string) => void;
  onRefreshJobs?: () => Promise<void> | void;
  onToast: (msg: string) => void;
  lastEventNonce: number;
  railHidden?: boolean;
  onToggleRail?: () => void;
}

export const WorkspaceScreen: React.FC<WorkspaceScreenProps> = ({
  jobId,
  initialSubTab = 'transcript',
  initialQueueFilter,
  onBackToJobs,
  onRefreshJobs,
  onToast,
  lastEventNonce,
  railHidden,
  onToggleRail,
}) => {
  const [subTab, setSubTab] = useState<WsSubTab>(initialSubTab);
  const [job, setJob] = useState<JobSummary | null>(null);
  const [pagesData, setPagesData] = useState<PagesResponse | null>(null);
  const [itemsData, setItemsData] = useState<ItemsResponse | null>(null);
  const [lines, setLines] = useState<SourceLine[]>([]);
  const [gate, setGate] = useState<GateResponse | null>(null);
  const [loadErr, setLoadErr] = useState<string | null>(null);
  const roster = useRoster(jobId, lastEventNonce);

  const [queueFilter, setQueueFilter] = useState<QueueFilter>(initialQueueFilter ?? 'open');
  const [selectedItemId, setSelectedItemId] = useState<string | null>(null);
  const [selectedLineId, setSelectedLineId] = useState<string | null>(null);
  const [undoStack, setUndoStack] = useState<UndoEntry[]>([]);
  const [redoStack, setRedoStack] = useState<UndoEntry[]>([]);

  // Responsive drawer, Focus mode, popovers & page scroll tracking
  const [focusMode, setFocusMode] = useState(false);
  const [queueCollapsed, setQueueCollapsed] = useState(() =>
    typeof window !== 'undefined' ? window.innerWidth < 1280 : false
  );
  const [queueOpen, setQueueOpen] = useState(false);
  const [inspOpen, setInspOpen] = useState(false);
  const [phasePopId, setPhasePopId] = useState<string | null>(null);
  const [shortcutsOpen, setShortcutsOpen] = useState(false);
  const [visiblePage, setVisiblePage] = useState(1);
  const docRef = useRef<HTMLDivElement | null>(null);
  const sheetRefs = useRef<Record<number, HTMLDivElement | null>>({});

  useEffect(() => {
    if (!phasePopId && !shortcutsOpen) return;
    const onPointerDown = (e: PointerEvent) => {
      const target = e.target as HTMLElement | null;
      if (target?.closest('.ps-popover')) return;
      setPhasePopId(null);
      setShortcutsOpen(false);
    };
    const onKeyDown = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        setPhasePopId(null);
        setShortcutsOpen(false);
      }
    };
    document.addEventListener('pointerdown', onPointerDown);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [phasePopId, shortcutsOpen]);

  // Audio playback state
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const [currentTime, setCurrentTime] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [follow, setFollow] = useState(true);
  const [gain, setGain] = useState<GainMode>('agc');
  const [clipTrigger, setClipTrigger] = useState<{ t0: number; t1: number; nonce: number } | null>(
    null
  );
  const [listenedIds, setListenedIds] = useState<Record<string, boolean>>({});
  const lastClipItemIdRef = useRef<string | null>(null);

  // Editor state (for either item edit or direct source-line edit)
  const [editingItem, setEditingItem] = useState(false);
  const [editText, setEditText] = useState('');
  const [editNote, setEditNote] = useState('');
  const [sourceEditOpen, setSourceEditOpen] = useState(false);
  const [sourceCode, setSourceCode] = useState('P');
  const [sourceText, setSourceText] = useState('');
  const [splitAt, setSplitAt] = useState(25);
  const [actionBusy, setActionBusy] = useState(false);
  const [building, setBuilding] = useState(false);
  const [actionErr, setActionErr] = useState<string | null>(null);
  const [recStartInput, setRecStartInput] = useState('');
  const [recEndInput, setRecEndInput] = useState('');
  const [recBoundsErr, setRecBoundsErr] = useState<string | null>(null);

  // Confirmations
  const [bulkOpen, setBulkOpen] = useState(false);
  const [protectedConfirm, setProtectedConfirm] = useState<{
    message: string;
    onConfirm: () => Promise<void>;
  } | null>(null);
  const [stageConfirm, setStageConfirm] = useState<StageRow | null>(null);
  const [rosterOpen, setRosterOpen] = useState(false);
  const [namesOpen, setNamesOpen] = useState(false);
  const [rosterDrafts, setRosterDrafts] = useState<Record<string, string>>({});
  const [rosterBusy, setRosterBusy] = useState(false);
  const [chainStatus, setChainStatus] = useState<ChainStatus | null>(null);

  const lineRefs = useRef<Record<string, HTMLDivElement | null>>({});

  useEffect(() => {
    setSubTab(initialSubTab);
  }, [initialSubTab]);

  const loadAll = useCallback(async () => {
    try {
      setLoadErr(null);
      const [jRes, pRes, iRes, lRes, gRes, cRes] = await Promise.all([
        api.getJob(jobId),
        api.getPages(jobId),
        api.getItems(jobId),
        api.getLines(jobId),
        api.getGate(jobId),
        api.getChain(jobId).catch(() => null),
      ]);
      setJob(jRes);
      setPagesData(pRes);
      setItemsData(iRes);
      setLines(lRes.lines);
      setGate(gRes);
      if (cRes) setChainStatus(cRes);


      const pendingItems = iRes.items.filter((x) => x.status === 'pending');
      setQueueFilter((prev) => {
        if (initialQueueFilter) return initialQueueFilter;
        if (prev === 'open' && pendingItems.length === 0 && iRes.items.length > 0) {
          return 'decided';
        }
        return prev;
      });

      setSelectedItemId((cur) => {
        if (cur && iRes.items.some((x) => x.id === cur)) return cur;
        return pendingItems[0]?.id ?? iRes.items[0]?.id ?? null;
      });
    } catch (e) {
      setLoadErr(e instanceof ApiError ? e.message : String(e));
    }
  }, [jobId, initialQueueFilter]);

  useEffect(() => {
    loadAll();
  }, [loadAll, lastEventNonce]);

  const allItems = itemsData?.items ?? [];
  const openItems = useMemo(() => allItems.filter((x) => x.status === 'pending'), [allItems]);
  const decidedItems = useMemo(() => allItems.filter((x) => x.status !== 'pending'), [allItems]);

  const filteredQueue = useMemo(() => {
    if (queueFilter === 'open') return openItems;
    if (queueFilter === 'decided') return decidedItems;
    return openItems.filter((x) => x.kind === queueFilter);
  }, [openItems, decidedItems, queueFilter]);

  const selectedItem = useMemo(
    () => allItems.find((x) => x.id === selectedItemId) ?? null,
    [allItems, selectedItemId]
  );

  const lineById = useMemo(() => {
    const m = new Map<string, SourceLine>();
    for (const l of lines) m.set(l.id, l);
    return m;
  }, [lines]);

  const activeSourceLine: SourceLine | null = useMemo(() => {
    const id = selectedLineId ?? selectedItem?.line_id ?? null;
    return id ? lineById.get(id) ?? null : null;
  }, [selectedLineId, selectedItem, lineById]);

  const itemsById = useMemo(() => {
    const m = new Map<string, ReviewItem>();
    for (const it of allItems) m.set(it.id, it);
    return m;
  }, [allItems]);

  const timelineTicks = useMemo<TimelineTick[]>(() => {
    const out: TimelineTick[] = [];
    for (const it of allItems) {
      if (it.start == null) continue;
      out.push({
        id: it.id,
        sec: it.start,
        pending: it.status === 'pending',
        kind: it.kind,
        label: `${TAG_ABBR[it.kind]} · ${it.id} · ${it.summary}`,
      });
    }
    return out;
  }, [allItems]);

  // Strong NAME speaker items eligible for bulk-accept
  const strongNameItems = useMemo(
    () =>
      openItems.filter((it) => {
        if (it.kind !== 'speaker') return false;
        const reason = String(it.proposal?.reason ?? '');
        const top = Array.isArray(it.proposal?.top) ? it.proposal.top : [];
        const bestScore = Array.isArray(top[0]) ? Number(top[0][2]) : 0;
        return Boolean(it.strong || reason === 'NAME' || bestScore >= 0.78);
      }),
    [openItems]
  );

  // Sync editor buffer when switching item or line
  useEffect(() => {
    setEditingItem(false);
    setSourceEditOpen(false);
    setActionErr(null);
    if (selectedItem) {
      const propText =
        typeof selectedItem.proposal?.fill === 'string'
          ? selectedItem.proposal.fill
          : typeof selectedItem.proposal?.text === 'string'
            ? selectedItem.proposal.text
            : typeof selectedItem.found === 'string' && selectedItem.found
              ? selectedItem.found
              : activeSourceLine?.text ?? '';
      setEditText(propText);
      setEditNote('');
    }
  }, [selectedItemId]);

  useEffect(() => {
    if (activeSourceLine) {
      setSourceCode(activeSourceLine.code);
      setSourceText(activeSourceLine.text);
      setSplitAt(Math.max(1, Math.floor(activeSourceLine.text.length / 2)));
    }
  }, [activeSourceLine?.id, activeSourceLine?.raw]);

  // M-4: what is typed in an editor box and not saved yet is kept on this PC and offered back (never auto-saved).
  const itemEditBase = selectedItem
    ? typeof selectedItem.proposal?.fill === 'string'
      ? selectedItem.proposal.fill
      : typeof selectedItem.proposal?.text === 'string'
        ? selectedItem.proposal.text
        : typeof selectedItem.found === 'string' && selectedItem.found
          ? selectedItem.found
          : activeSourceLine?.text ?? ''
    : '';
  const lineDraft = useEditDraft(
    jobId,
    sourceEditOpen && activeSourceLine ? `line:${activeSourceLine.id}` : null,
    activeSourceLine?.text ?? '',
    sourceText,
    setSourceText
  );
  const itemDraft = useEditDraft(
    jobId,
    editingItem && selectedItem ? `item:${selectedItem.id}` : null,
    itemEditBase,
    editText,
    setEditText
  );

  useEffect(() => {
    if (!job || !selectedItem || selectedItem.kind !== 'record') {
      setRecBoundsErr(null);
      return;
    }
    const { startMin, endMin } = extractRecordBounds(job);
    const activeStart =
      startMin != null
        ? startMin * 60
        : selectedItem.proposal?.start != null
          ? Number(selectedItem.proposal.start)
          : null;
    const activeEnd =
      endMin != null
        ? endMin * 60
        : selectedItem.proposal?.end != null
          ? Number(selectedItem.proposal.end)
          : null;
    setRecStartInput(activeStart != null ? mmss(activeStart) : '');
    setRecEndInput(activeEnd != null ? mmss(activeEnd) : '');
    setRecBoundsErr(null);
  }, [job, selectedItem]);

  // Follow-along line index calculation (tolerates gaps/null timestamps)
  const playingPageKey = useMemo(() => {
    if (!pagesData) return null;
    let bestKey: string | null = null;
    let bestStart = -1;
    for (const p of pagesData.pages) {
      for (const ln of p.lines) {
        if (ln.start != null && ln.start <= currentTime && ln.start >= bestStart) {
          bestStart = ln.start;
          bestKey = `p${p.page}:${ln.n}`;
        }
      }
    }
    return bestKey;
  }, [pagesData, currentTime]);

  useEffect(() => {
    if (!follow || !playing || !playingPageKey) return;
    const el = lineRefs.current[playingPageKey];
    if (el) {
      el.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
    }
  }, [follow, playing, playingPageKey]);

  const jumpToPageLine = useCallback((pageLine: string) => {
    const clean = pageLine.trim();
    const el = lineRefs.current[clean];
    if (el) {
      el.scrollIntoView({ block: 'center', behavior: 'smooth' });
    }
  }, []);

  const selectItem = useCallback(
    (item: ReviewItem) => {
      setSelectedItemId(item.id);
      setSelectedLineId(item.line_id);
      setInspOpen(true);
      if (item.page_line) {
        jumpToPageLine(item.page_line);
      }
      if (item.start != null && audioRef.current) {
        const t = Math.max(0, item.start - 1);
        audioRef.current.currentTime = t;
        setCurrentTime(t);
      }
    },
    [jumpToPageLine]
  );

  const playContextClip = useCallback(
    (item: ReviewItem | null, line: PageLine | null = null) => {
      const s = item?.start ?? line?.start;
      const e = item?.end ?? line?.end ?? (s != null ? s + 5 : null);
      if (s == null) return;
      const t0 = Math.max(0, s - 1.5);
      const t1 = Math.max(t0 + 2, (e ?? s + 4) + 1.5);
      if (item) lastClipItemIdRef.current = item.id;
      setClipTrigger({ t0, t1, nonce: Date.now() });
    },
    []
  );

  const handleClipFinished = useCallback(() => {
    const id = lastClipItemIdRef.current;
    if (id) {
      setListenedIds((prev) => ({ ...prev, [id]: true }));
    }
  }, []);

  const needsListen = Boolean(
    selectedItem &&
      selectedItem.status === 'pending' &&
      job?.audio &&
      selectedItem.start != null &&
      AUDIO_GATED_KINDS.has(selectedItem.kind) &&
      !listenedIds[selectedItem.id]
  );

  const selectNextPending = useCallback(
    (excludeId: string) => {
      const next = openItems.find((x) => x.id !== excludeId) ?? null;
      if (next) {
        setSelectedItemId(next.id);
        setSelectedLineId(next.line_id);
      }
    },
    [openItems]
  );

  const decide = async (
    item: ReviewItem,
    action: 'accept' | 'edit' | 'reject' | 'keep',
    confirmProtected = false
  ) => {
    if (action === 'accept' && needsListen && !confirmProtected) {
      playContextClip(item);
      setActionErr('Play the clip (P) first so every uncertain span is verified by ear.');
      return;
    }
    setActionBusy(true);
    setActionErr(null);
    try {
      let editPayload: string | Record<string, unknown> | undefined;
      if (action === 'edit') {
        if (item.kind === 'speaker') {
          editPayload = editText.trim() || sourceCode;
        } else {
          editPayload = editText;
        }
      }
      await api.decideItem(jobId, item.id, {
        action,
        ...(editPayload !== undefined ? { edit: editPayload } : {}),
        ...(editNote.trim() ? { note: editNote.trim() } : {}),
        ...(confirmProtected ? { confirm_protected: true } : {}),
      });
      onToast(`Saved ${action} on ${item.id}.`);
      itemDraft.clear();
      setEditingItem(false);
      await loadAll();
      selectNextPending(item.id);
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        const det = (e.detail ?? {}) as Record<string, unknown>;
        if (det.protected || String(e.message).toLowerCase().includes('protected')) {
          setProtectedConfirm({
            message: `${e.message}. Confirm this change intentionally alters a protected disfluency/punctuation token?`,
            onConfirm: () => decide(item, action, true),
          });
        } else {
          // the engine's reason is the message (one plain sentence); terse older ones get the usual hint
          const msg = String(e.message).trim();
          setActionErr(/[.!?]$/.test(msg) ? msg : `${msg}. Refresh the item before retrying.`);
        }
      } else {
        setActionErr(e instanceof ApiError ? e.message : String(e));
      }
    } finally {
      setActionBusy(false);
    }
  };

  const applySourceOp = async (
    op: 'edit' | 'relabel' | 'split' | 'merge',
    confirmProtected = false,
    codeOverride?: string
  ) => {
    if (!activeSourceLine) return;
    setActionBusy(true);
    setActionErr(null);
    try {
      const idx = lines.findIndex((l) => l.id === activeSourceLine.id);
      const nextLine = idx >= 0 ? lines[idx + 1] : undefined;

      const capturedLine = { ...activeSourceLine };
      const capturedSplitAt = splitAt;
      const capturedSourceText = sourceText;
      const capturedSourceCode = codeOverride ?? sourceCode;
      const capturedNextLine = nextLine ? { ...nextLine } : undefined;

      let historyEntry: UndoEntry | null = null;
      if (op === 'split') {
        historyEntry = {
          description: `split on ${humanTurnLabel(capturedLine.id)}`,
          undo: async () => {
            const curLines = (await api.getLines(jobId)).lines;
            const targetIdx = curLines.findIndex((l) => l.id === capturedLine.id);
            if (targetIdx === -1 || targetIdx + 1 >= curLines.length) {
              throw new Error('Cannot undo split: target line no longer found.');
            }
            const l1 = curLines[targetIdx];
            const l2 = curLines[targetIdx + 1];
            await api.editLine(jobId, {
              line_id: l1.id,
              expect: l1.raw,
              op: 'merge',
              next_id: l2.id,
              next_expect: l2.raw,
              confirm_protected: true,
            });
          },
          redo: async () => {
            const curLines = (await api.getLines(jobId)).lines;
            const target = curLines.find((l) => l.id === capturedLine.id);
            if (!target) throw new Error('Cannot redo split: target line no longer found.');
            await api.editLine(jobId, {
              line_id: target.id,
              expect: target.raw,
              op: 'split',
              at: capturedSplitAt,
              confirm_protected: true,
            });
          },
        };
      } else if (op === 'merge' && capturedNextLine) {
        historyEntry = {
          description: `merge on ${humanTurnLabel(capturedLine.id)}`,
          undo: async () => {
            const curLines = (await api.getLines(jobId)).lines;
            const target = curLines.find((l) => l.id === capturedLine.id);
            if (!target) throw new Error('Cannot undo merge: line not found.');
            await api.editLine(jobId, {
              line_id: target.id,
              expect: target.raw,
              op: 'split',
              at: capturedLine.text.length,
              code: capturedNextLine.code,
              confirm_protected: true,
            });
          },
          redo: async () => {
            const curLines = (await api.getLines(jobId)).lines;
            const targetIdx = curLines.findIndex((l) => l.id === capturedLine.id);
            if (targetIdx === -1 || targetIdx + 1 >= curLines.length) throw new Error('Cannot redo merge.');
            const l1 = curLines[targetIdx];
            const l2 = curLines[targetIdx + 1];
            await api.editLine(jobId, {
              line_id: l1.id,
              expect: l1.raw,
              op: 'merge',
              next_id: l2.id,
              next_expect: l2.raw,
              confirm_protected: true,
            });
          },
        };
      } else if (op === 'edit') {
        historyEntry = {
          description: `edit on ${humanTurnLabel(capturedLine.id)}`,
          undo: async () => {
            const curLines = (await api.getLines(jobId)).lines;
            const target = curLines.find((l) => l.id === capturedLine.id);
            if (!target) throw new Error('Cannot undo edit: line not found.');
            await api.editLine(jobId, {
              line_id: target.id,
              expect: target.raw,
              op: 'edit',
              text: capturedLine.text,
              confirm_protected: true,
            });
          },
          redo: async () => {
            const curLines = (await api.getLines(jobId)).lines;
            const target = curLines.find((l) => l.id === capturedLine.id);
            if (!target) throw new Error('Cannot redo edit: line not found.');
            await api.editLine(jobId, {
              line_id: target.id,
              expect: target.raw,
              op: 'edit',
              text: capturedSourceText,
              confirm_protected: true,
            });
          },
        };
      } else if (op === 'relabel') {
        historyEntry = {
          description: `speaker change on ${humanTurnLabel(capturedLine.id)}`,
          undo: async () => {
            const curLines = (await api.getLines(jobId)).lines;
            const target = curLines.find((l) => l.id === capturedLine.id);
            if (!target) throw new Error('Cannot undo speaker change: line not found.');
            await api.editLine(jobId, {
              line_id: target.id,
              expect: target.raw,
              op: 'relabel',
              code: capturedLine.code,
              confirm_protected: true,
            });
          },
          redo: async () => {
            const curLines = (await api.getLines(jobId)).lines;
            const target = curLines.find((l) => l.id === capturedLine.id);
            if (!target) throw new Error('Cannot redo speaker change: line not found.');
            await api.editLine(jobId, {
              line_id: target.id,
              expect: target.raw,
              op: 'relabel',
              code: capturedSourceCode,
              confirm_protected: true,
            });
          },
        };
      }

      await api.editLine(jobId, {
        line_id: activeSourceLine.id,
        expect: activeSourceLine.raw,
        op,
        text: op === 'edit' ? sourceText : undefined,
        code: op === 'relabel' ? codeOverride ?? sourceCode : undefined,
        at: op === 'split' ? splitAt : undefined,
        next_id: op === 'merge' ? nextLine?.id : undefined,
        next_expect: op === 'merge' ? nextLine?.raw : undefined,
        ...(confirmProtected ? { confirm_protected: true } : {}),
      });
      onToast(
        op === 'relabel'
          ? `Speaker updated on ${humanTurnLabel(activeSourceLine.id)}.`
          : `Saved ${op} on ${humanTurnLabel(activeSourceLine.id)}.`
      );
      if (historyEntry) {
        setUndoStack((prev) => [...prev, historyEntry!]);
        setRedoStack([]);
      }
      lineDraft.clear();
      setSourceEditOpen(false);
      await loadAll();
    } catch (e) {
      if (e instanceof ApiError && e.status === 409) {
        const det = (e.detail ?? {}) as Record<string, unknown>;
        if (det.protected || String(e.message).toLowerCase().includes('protected')) {
          setProtectedConfirm({
            message: `${e.message}. Proceed anyway?`,
            onConfirm: () => applySourceOp(op, true, codeOverride),
          });
        } else {
          setActionErr(`Stale line (409): ${e.message}. Reloaded latest text recommended.`);
        }
      } else {
        setActionErr(e instanceof ApiError ? e.message : String(e));
      }
    } finally {
      setActionBusy(false);
    }
  };

  const handleUndo = async () => {
    if (undoStack.length === 0 || actionBusy) return;
    const entry = undoStack[undoStack.length - 1];
    setActionBusy(true);
    setActionErr(null);
    try {
      await entry.undo();
      setUndoStack((prev) => prev.slice(0, -1));
      setRedoStack((prev) => [...prev, entry]);
      onToast(`Undid: ${entry.description}`);
      await loadAll();
    } catch (e) {
      setActionErr(e instanceof ApiError ? e.message : String(e));
    } finally {
      setActionBusy(false);
    }
  };

  const handleRedo = async () => {
    if (redoStack.length === 0 || actionBusy) return;
    const entry = redoStack[redoStack.length - 1];
    setActionBusy(true);
    setActionErr(null);
    try {
      await entry.redo();
      setRedoStack((prev) => prev.slice(0, -1));
      setUndoStack((prev) => [...prev, entry]);
      onToast(`Redid: ${entry.description}`);
      await loadAll();
    } catch (e) {
      setActionErr(e instanceof ApiError ? e.message : String(e));
    } finally {
      setActionBusy(false);
    }
  };

  const handleBulkAccept = async () => {
    if (!strongNameItems.length) return;
    setActionBusy(true);
    setActionErr(null);
    try {
      await api.bulkAcceptItems(
        jobId,
        strongNameItems.map((x) => x.id)
      );
      setBulkOpen(false);
      onToast(`Accepted ${strongNameItems.length} strong NAME match(es).`);
      await loadAll();
    } catch (e) {
      setActionErr(e instanceof ApiError ? e.message : String(e));
    } finally {
      setActionBusy(false);
    }
  };

  const handleCommitRecord = async (startSec: number, endSec: number | null) => {
    try {
      await api.setRecord(jobId, Number(startSec.toFixed(2)), endSec != null ? Number(endSec.toFixed(2)) : null);
      onToast(`Record bounds saved (${mmss(startSec)}${endSec != null ? ` – ${mmss(endSec)}` : ''}).`);
      await loadAll();
    } catch (e) {
      onToast(e instanceof ApiError ? e.message : String(e));
    }
  };

  const handleRunStage = async (st: StageRow, confirmed = false) => {
    if (st.stage === 'build') {
      await handleBuild(true);
      return;
    }
    if (st.status === 'done' && !confirmed) {
      setStageConfirm(st);
      return;
    }
    try {
      // Guardrail: never pass --apply to speakers
      await api.runStage(jobId, st.stage as Exclude<StageName, 'build'>, []);
      setPhasePopId(null);
      setStageConfirm(null);
      onToast(`Queued stage "${st.label}".`);
      await loadAll();
    } catch (e) {
      onToast(e instanceof ApiError ? e.message : String(e));
    }
  };

  const [delivering, setDelivering] = useState(false);

  const handleBuild = async (pdf: boolean) => {
    setBuilding(true);
    try {
      const res = await api.buildVersion(jobId, pdf);
      onToast(`Build v${res.version} queued.`);
      await loadAll();
      await onRefreshJobs?.();
    } catch (e) {
      onToast(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBuilding(false);
    }
  };

  const handleDeliver = async () => {
    const latestVer =
      job?.versions?.[job.versions.length - 1]?.version ??
      job?.latest_version ??
      job?.delivered?.version ??
      1;
    setDelivering(true);
    try {
      const res = await api.deliver(jobId, latestVer);
      onToast(
        `Marked as Delivered (v${latestVer}) and saved final package to ${res.to || 'local output folder'}.`
      );
      await loadAll();
      await onRefreshJobs?.();
    } catch (e) {
      onToast(e instanceof ApiError ? e.message : String(e));
    } finally {
      setDelivering(false);
    }
  };

  // Global Workspace Keyboard Shortcuts
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (subTab !== 'transcript') return;
      const target = e.target as HTMLElement | null;
      const inInput =
        target &&
        (target.tagName === 'INPUT' ||
          target.tagName === 'TEXTAREA' ||
          target.tagName === 'SELECT' ||
          target.isContentEditable);

      if (e.key === 'Escape') {
        setPhasePopId(null);
        setQueueOpen(false);
        setInspOpen(false);
        return;
      }

      if (e.key === 'F4' || (!inInput && e.code === 'Space')) {
        e.preventDefault();
        const el = audioRef.current;
        if (el) {
          if (el.paused) el.play().catch(() => {});
          else el.pause();
        }
        return;
      }
      if (e.key === 'F3') {
        e.preventDefault();
        if (audioRef.current) {
          audioRef.current.currentTime = Math.max(0, audioRef.current.currentTime - 2);
        }
        return;
      }
      if (e.key === 'F5') {
        e.preventDefault();
        if (audioRef.current) {
          audioRef.current.currentTime = audioRef.current.currentTime + 2;
        }
        return;
      }

      if (inInput) return;

      if ((e.ctrlKey || e.metaKey) && (e.key === 'z' || e.key === 'Z')) {
        e.preventDefault();
        if (e.shiftKey) {
          handleRedo();
        } else {
          handleUndo();
        }
        return;
      }
      if ((e.ctrlKey || e.metaKey) && (e.key === 'y' || e.key === 'Y')) {
        e.preventDefault();
        handleRedo();
        return;
      }

      if (e.key === 'f' || e.key === 'F') {
        e.preventDefault();
        setFocusMode((v) => !v);
      } else if (e.key === 'p' || e.key === 'P') {
        e.preventDefault();
        if (selectedItem) playContextClip(selectedItem);
      } else if (e.key === 'a' || e.key === 'A') {
        if (selectedItem && selectedItem.status === 'pending') {
          e.preventDefault();
          decide(selectedItem, 'accept');
        }
      } else if (e.key === 'k' || e.key === 'K') {
        if (selectedItem && selectedItem.status === 'pending') {
          e.preventDefault();
          decide(selectedItem, 'keep');
        }
      } else if (e.key === 'r' || e.key === 'R') {
        if (selectedItem && selectedItem.status === 'pending') {
          e.preventDefault();
          decide(selectedItem, 'reject');
        }
      } else if (e.key === 'e' || e.key === 'E') {
        if (selectedItem) {
          e.preventDefault();
          setEditingItem((v) => !v);
        }
      } else if (e.key === 'j' || e.key === 'ArrowDown') {
        const idx = filteredQueue.findIndex((x) => x.id === selectedItemId);
        if (filteredQueue.length > 0) {
          e.preventDefault();
          const next = filteredQueue[(idx + 1) % filteredQueue.length];
          selectItem(next);
        }
      } else if (e.key === 'ArrowUp') {
        const idx = filteredQueue.findIndex((x) => x.id === selectedItemId);
        if (filteredQueue.length > 0) {
          e.preventDefault();
          const prev = filteredQueue[(idx - 1 + filteredQueue.length) % filteredQueue.length];
          selectItem(prev);
        }
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [subTab, selectedItem, selectedItemId, filteredQueue, playContextClip, selectItem, handleUndo, handleRedo]);

  if (loadErr) {
    return (
      <div style={{ padding: 28 }}>
        <div className="ps-gap-notice" style={{ borderStyle: 'solid' }}>
          <b>Could not load workspace for {jobId}:</b> {loadErr}
        </div>
        <button type="button" className="btn btn-secondary" style={{ marginTop: 12 }} onClick={onBackToJobs}>
          ← Back to jobs
        </button>
      </div>
    );
  }

  if (!job || !pagesData || !itemsData) {
    return <div style={{ padding: 32 }}>Loading workspace…</div>;
  }

  const counts = itemsData.counts;
  const openCount = openItems.length;
  const { startMin: recStartMin, endMin: recEndMin } = extractRecordBounds(job);
  const recordStartSec = recStartMin != null ? recStartMin * 60 : null;
  const recordEndSec = recEndMin != null ? recEndMin * 60 : null;
  const stagesByName = new Map(job.stages.map((s) => [s.stage, s]));

  const latestVersion =
    job.versions?.[job.versions.length - 1]?.version ?? job.latest_version ?? null;

  // Live 55-char preview for item editor or source editor
  const itemPreviewLines = wrapRecordText(
    activeSourceLine?.code ?? 'P',
    editText || ' '
  );
  const sourcePreviewLines = wrapRecordText(sourceCode || 'P', sourceText || ' ');

  const anyRunningStage = job.stages.some(
    (st) => st.status === 'running' || st.status === 'queued'
  );

  const pageNumbers = pagesData.pages.map((p) => p.page);
  const currentPageNum = pageNumbers.includes(visiblePage) ? visiblePage : (pageNumbers[0] ?? 1);
  const currentPageIdx = Math.max(0, pageNumbers.indexOf(currentPageNum));

  const scrollToPage = (pageNum: number) => {
    setVisiblePage(pageNum);
    sheetRefs.current[pageNum]?.scrollIntoView({ behavior: 'smooth', block: 'start' });
  };

  const handleDocScroll = () => {
    const container = docRef.current;
    if (!container || pageNumbers.length === 0) return;
    const topThreshold = container.getBoundingClientRect().top + 80;
    let bestPage = pageNumbers[0];
    for (const p of pageNumbers) {
      const el = sheetRefs.current[p];
      if (!el) continue;
      if (el.getBoundingClientRect().top <= topThreshold) {
        bestPage = p;
      } else {
        break;
      }
    }
    if (bestPage !== visiblePage) setVisiblePage(bestPage);
  };

  const quickSpeakers = [
    ...Object.entries(roster.labels).map(([code, label]) => ({
      code,
      label: label.replace(/:\s*$/, ''),
    })),
    { code: 'C', label: 'THE COURT' },
    { code: 'W', label: 'THE WITNESS' },
  ]
    .filter((s, idx, arr) => s.code !== 'U' && arr.findIndex((x) => x.code === s.code) === idx)
    .slice(0, 4);

  return (
    <div className={`ws ${focusMode ? 'ws-focus' : ''}`}>
      {/* Two-Tier Workspace Header: Row 1 Context & Tools, Row 2 Clean Underline Tabs */}
      <div className="ws-topbar">
        <div className="ws-topbar-row1">
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0, flex: '1 1 auto' }}>
            {onToggleRail && (
              <button
                type="button"
                className="ps-mobile-brand-trigger"
                onClick={onToggleRail}
                title={railHidden ? 'Open navigation sidebar' : 'Close navigation sidebar'}
                aria-label="Open navigation sidebar"
              >
                <ProScriptsLogo size={20} />
              </button>
            )}
            <span
              className="ellip"
              style={{ fontWeight: 800, fontSize: 14, color: 'var(--color-text)' }}
              title={`${job.case} · ${job.title || job.hearing_date || job.date}`}
            >
              {job.case}
            </span>
            <span
              className="tnum"
              style={{ fontSize: 12, color: 'var(--color-muted)', whiteSpace: 'nowrap', flexShrink: 0 }}
            >
              {job.audio_exists
                ? formatDurationMin(job.body_minutes, job.record)
                : 'Text & Formatting Mode'}{' '}
              · {pagesData.total_pages} pp
              {pagesData.lines_per_page ? ` (${pagesData.lines_per_page} lpp)` : ''}
            </span>
            {subTab === 'transcript' && job.audio_exists && job.alignment !== 'current' && (
              <StatusLabel tone="accent" label={`Align: ${job.alignment}`} />
            )}
          </div>

          {subTab === 'transcript' && (
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
              <div
                style={{
                  display: 'flex',
                  alignItems: 'center',
                  background: 'var(--color-surface)',
                  border: '1px solid var(--color-divider)',
                  borderRadius: 6,
                  overflow: 'hidden',
                  marginRight: 2,
                }}
              >
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  style={{
                    padding: '3px 7px',
                    height: 28,
                    borderRadius: 0,
                    opacity: undoStack.length === 0 ? 0.35 : 1,
                    cursor: undoStack.length === 0 ? 'default' : 'pointer',
                  }}
                  disabled={undoStack.length === 0 || actionBusy}
                  onClick={handleUndo}
                  title={undoStack.length > 0 ? `Undo ${undoStack[undoStack.length - 1].description} (Ctrl+Z)` : 'Undo (Ctrl+Z)'}
                  aria-label="Undo"
                >
                  <Undo2 size={13} />
                </button>
                <div style={{ width: 1, height: 16, background: 'var(--color-divider)' }} />
                <button
                  type="button"
                  className="btn btn-ghost btn-sm"
                  style={{
                    padding: '3px 7px',
                    height: 28,
                    borderRadius: 0,
                    opacity: redoStack.length === 0 ? 0.35 : 1,
                    cursor: redoStack.length === 0 ? 'default' : 'pointer',
                  }}
                  disabled={redoStack.length === 0 || actionBusy}
                  onClick={handleRedo}
                  title={redoStack.length > 0 ? `Redo ${redoStack[redoStack.length - 1].description} (Ctrl+Y)` : 'Redo (Ctrl+Y)'}
                  aria-label="Redo"
                >
                  <Redo2 size={13} />
                </button>
              </div>
              {!focusMode && (
                <div className="ps-popover">
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() => {
                      setShortcutsOpen(false);
                      setPhasePopId((cur) => (cur === 'tools' ? null : 'tools'));
                    }}
                  >
                    {anyRunningStage && (
                      <span
                        style={{
                          width: 6,
                          height: 6,
                          background: 'var(--color-accent)',
                          animation: 'psPulse 1.4s infinite',
                        }}
                      />
                    )}
                    Transcript tools <ChevronDown size={12} />
                  </button>
                  {phasePopId === 'tools' && (
                    <div className="pop" style={{ top: 'calc(100% + 6px)', right: 0, width: 'min(420px, 92vw)', padding: 14 }}>
                      <div className="ps-section-head" style={{ marginBottom: 8 }}>
                        <div className="ps-kicker">Transcript Engine</div>
                        {latestVersion != null && (
                          <span className="tnum" style={{ fontSize: 11, color: 'var(--color-muted)' }}>
                            Build v{latestVersion}
                          </span>
                        )}
                      </div>
                      <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                        {PHASE_GROUPS.map((grp) => (
                          <div key={grp.id} className="ps-section-hair" style={{ paddingTop: 8, gap: 4 }}>
                            <div style={{ fontSize: 11.5, fontWeight: 700 }}>{grp.label}</div>
                            {grp.stages.map((stName) => {
                              const st = stagesByName.get(stName);
                              if (!st) return null;
                              const isStale =
                                Boolean(st.stale) ||
                                (stName === 'align' && job.alignment === 'stale') ||
                                (stName === 'build' && Boolean(job.versions?.[job.versions.length - 1]?.stale));
                              const info = stageStatusInfo(st.status, isStale);
                              return (
                                <React.Fragment key={stName}>
                                <div
                                  style={{
                                    display: 'flex',
                                    alignItems: 'center',
                                    justifyContent: 'space-between',
                                    gap: 10,
                                    padding: '3px 0',
                                    fontSize: 12,
                                  }}
                                >
                                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                                    <span
                                      style={{
                                        width: 6,
                                        height: 6,
                                        flexShrink: 0,
                                        background:
                                          st.status === 'done' && isStale
                                            ? '#d97706'
                                            : statusDotColor(st.status),
                                      }}
                                    />
                                    <span>{st.label}</span>
                                  </div>
                                  <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
                                    <StatusLabel tone={info.tone} label={info.label} />
                                    <button
                                      type="button"
                                      className="btn btn-secondary btn-sm"
                                      style={{ padding: '2px 7px', fontSize: 11 }}
                                      disabled={st.status === 'running' || st.status === 'queued'}
                                      title={stageRunTooltip(stName, st.status === 'done')}
                                      onClick={() => handleRunStage(st)}
                                    >
                                      <RefreshCw size={10} /> {st.status === 'done' ? 'Re-run' : 'Run'}
                                    </button>
                                  </div>
                                </div>
                                {st.attention && (
                                  <div data-testid="stage-attention" style={{ fontSize: 11, color: 'var(--status-amber-fg, #92400E)', padding: '0 0 3px 14px' }}>
                                    {st.attention}
                                  </div>
                                )}
                                {(st.status === 'failed' || st.status === 'interrupted') && st.error_summary && (
                                  <div role="alert" style={{ fontSize: 11, color: 'var(--color-accent-700)', padding: '0 0 3px 14px' }}>
                                    {st.error_summary}
                                  </div>
                                )}
                                </React.Fragment>
                              );
                            })}
                          </div>
                        ))}
                      </div>
                      <div className="ps-section-hair" style={{ marginTop: 10, paddingTop: 10, gap: 8 }}>
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          style={{ justifyContent: 'center' }}
                          onClick={async () => {
                            setPhasePopId(null);
                            try {
                              const res = await api.scanGlossary(jobId);
                              onToast(`Glossary name scan checked ${res.terms_checked} term(s), added ${res.added} item(s).`);
                              await loadAll();
                            } catch (e) {
                              setActionErr(e instanceof ApiError ? e.message : String(e));
                            }
                          }}
                        >
                          Scan names against glossary
                        </button>
                        <div style={{ borderTop: '1px solid var(--color-divider)', paddingTop: 8, display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 6 }}>
                          <a className="btn btn-ink btn-sm" style={{ justifyContent: 'center' }} href={api.exportUrl(jobId, 'docx')} download>
                            <Download size={11} /> Export DOCX
                          </a>
                          <a className="btn btn-ink btn-sm" style={{ justifyContent: 'center' }} href={api.exportUrl(jobId, 'pdf')} download>
                            <Download size={11} /> Export PDF
                          </a>
                        </div>
                      </div>
                    </div>
                  )}
                </div>
              )}

              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => {
                  const init: Record<string, string> = {};
                  for (const [k, v] of Object.entries(roster.labels)) {
                    init[k] = v;
                  }
                  setRosterDrafts(init);
                  setRosterOpen(true);
                }}
                title="View and batch-rename extracted speaker labels"
              >
                <Users size={13} /> Speakers ({Object.keys(roster.labels).length})
              </button>

              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => setNamesOpen(true)}
                title="The names the speech recognizer is told to expect: see, edit and pin them"
              >
                <Pin size={13} /> Expected names
              </button>

              <div className="ps-popover">
                <button
                  type="button"
                  className="btn btn-ghost btn-icon"
                  style={{ width: 28, height: 28 }}
                  onClick={() => {
                    setPhasePopId(null);
                    setShortcutsOpen((v) => !v);
                  }}
                  title="Keyboard shortcuts"
                  aria-label="Keyboard shortcuts"
                >
                  <Keyboard size={14} />
                </button>
                {shortcutsOpen && (
                  <div className="pop" style={{ top: 'calc(100% + 6px)', right: 0, width: 240, padding: 12 }}>
                    <div className="ps-kicker" style={{ marginBottom: 8 }}>Keyboard shortcuts</div>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 6, fontSize: 12 }}>
                      {[
                        ['Ctrl+Z', 'Undo last edit / split'],
                        ['Ctrl+Y', 'Redo last edit'],
                        ['Space', 'Play / Pause'],
                        ['P', 'Play isolated clip'],
                        ['A', 'Accept proposal'],
                        ['E', 'Edit text or speaker'],
                        ['K', 'Keep original'],
                        ['R', 'Reject proposal'],
                        ['J / ↓', 'Next queue item'],
                        ['F', 'Toggle Focus mode'],
                      ].map(([k, desc]) => (
                        <div key={k} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                          <span style={{ color: 'var(--color-muted)' }}>{desc}</span>
                          <kbd className="ps-kbd">{k}</kbd>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>

              <button
                type="button"
                className="btn btn-secondary btn-sm"
                onClick={() => setFocusMode((v) => !v)}
                title="Toggle Focus mode (F)"
              >
                {focusMode ? <Minimize2 size={13} /> : <Maximize2 size={13} />}
                {focusMode ? 'Exit focus' : 'Focus'}
              </button>
            </div>
          )}
        </div>

        <nav className="ws-topbar-tabs ps-tabs" style={{ borderBottom: 0 }}>
          {(
            [
              ['transcript', '1. Transcript & Audio'],
              ['front', '2. Cover & Attorneys'],
              ['index', '3. Index Pages'],
              ['checks', `4. Final Checklist (${gate?.met ?? 0}/${gate?.of ?? 7})`],
              ['audit', '5. Change History'],
            ] as [WsSubTab, string][]
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              className={`ps-tab ${subTab === id ? 'is-active' : ''}`}
              onClick={() => setSubTab(id)}
            >
              {label}
            </button>
          ))}
        </nav>
      </div>

      {/* Chain Status Banner */}
      {chainStatus && chainStatus.state !== 'off' && chainStatus.state !== 'idle' && chainStatus.state !== 'review' && chainStatus.state !== 'complete' && (
        <div
          style={{
            padding: '6px 16px',
            fontSize: 13,
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            gap: 12,
            background:
              chainStatus.state === 'halted'
                ? '#fef2f2'
                : chainStatus.state === 'waiting_record'
                ? '#f0f9ff'
                : chainStatus.state === 'attention'
                ? '#fffbeb'
                : '#f8fafc',
            borderBottom:
              chainStatus.state === 'halted'
                ? '1px solid #fecaca'
                : chainStatus.state === 'waiting_record'
                ? '1px solid #bae6fd'
                : chainStatus.state === 'attention'
                ? '1px solid #fde68a'
                : '1px solid #e2e8f0',
            color:
              chainStatus.state === 'halted'
                ? '#991b1b'
                : chainStatus.state === 'waiting_record'
                ? '#0369a1'
                : chainStatus.state === 'attention'
                ? '#92400e'
                : '#334155',
          }}
        >
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            {chainStatus.state === 'running' ? (
              <RefreshCw size={14} className="spin" style={{ color: 'var(--color-primary)' }} />
            ) : chainStatus.state === 'halted' ? (
              <AlertTriangle size={15} style={{ color: '#dc2626' }} />
            ) : (
              <InfoPopover title="Pipeline Notice" summary={chainStatus.message} />
            )}
            <span>
              <b>
                {chainStatus.state === 'running'
                  ? 'Unattended Chain Active:'
                  : chainStatus.state === 'halted'
                  ? 'Pipeline Halted:'
                  : chainStatus.state === 'waiting_record'
                  ? 'Record Confirmation Required:'
                  : 'Action Needed:'}
              </b>{' '}
              {chainStatus.message}
            </span>
          </div>
          {chainStatus.state === 'halted' && (
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              style={{ padding: '2px 10px', height: 26, fontSize: 12, flexShrink: 0 }}
              onClick={async () => {
                try {
                  await api.resumeChain(jobId);
                  onToast('Resumed automatic chain.');
                  await loadAll();
                } catch (e) {
                  onToast(e instanceof ApiError ? e.message : String(e));
                }
              }}
            >
              <RefreshCw size={12} style={{ marginRight: 4 }} />
              Resume Chain
            </button>
          )}
          {chainStatus.action === 'refresh' && (
            <button
              type="button"
              className="btn btn-secondary btn-sm"
              data-testid="chain-refresh"
              style={{ padding: '2px 10px', height: 26, fontSize: 12, flexShrink: 0 }}
              onClick={async () => {
                try {
                  const r = await api.refreshChain(jobId);
                  onToast(`Bringing ${r.queued.length} check${r.queued.length === 1 ? '' : 's'} up to date.`);
                  await loadAll();
                } catch (e) {
                  onToast(e instanceof ApiError ? e.message : String(e));
                }
              }}
            >
              <RefreshCw size={12} style={{ marginRight: 4 }} />
              Bring checks up to date
            </button>
          )}
        </div>
      )}
      {chainStatus && chainStatus.state === 'off' && job?.audio_exists && (
        <div
          data-testid="chain-off"
          style={{ padding: '4px 16px', fontSize: 12.5, display: 'flex', alignItems: 'center', gap: 10, borderBottom: '1px solid var(--color-divider)' }}
        >
          <span style={{ color: 'var(--color-muted)' }}>
            The remaining steps (skipped-speech sweep, inaudible recovery, speaker check, name check at the audio) are
            started by hand on this job.
          </span>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={async () => {
              try {
                await api.updateJob(jobId, { auto_pipeline: true });
                onToast('The remaining steps will now run by themselves.');
                await loadAll();
              } catch (e) {
                onToast(e instanceof ApiError ? e.message : String(e));
              }
            }}
          >
            Run them by themselves
          </button>
        </div>
      )}

      {/* Tab Body */}
      <div style={{ flex: 1, minHeight: 0, display: 'flex', flexDirection: 'column' }}>
        {subTab === 'transcript' && (
          <>
            <div
              className={`ws-panes ${queueCollapsed ? 'is-q-collapsed ' : ''}${queueOpen ? 'q-open' : ''} ${inspOpen ? 'insp-open' : ''}`}
            >
              {/* Narrow mini-rail */}
              <div className="ws-queue-mini">
                <button
                  type="button"
                  className="btn btn-secondary btn-icon"
                  onClick={() => {
                    if (queueCollapsed && window.innerWidth > 1180) {
                      setQueueCollapsed(false);
                    } else {
                      setQueueOpen((v) => !v);
                    }
                  }}
                  title="Expand review queues"
                  aria-label="Expand review queues"
                >
                  <PanelLeftOpen size={16} />
                </button>
                <span
                  className="tnum"
                  style={{
                    fontSize: 11,
                    fontWeight: 800,
                    color: openCount > 0 ? 'var(--color-accent)' : 'var(--status-green-fg)',
                  }}
                >
                  {openCount}
                </span>
              </div>

              {/* Left Queue Rail */}
              <aside className="ws-queue-full">
                <div
                  style={{
                    padding: '10px 12px 8px',
                    borderBottom: '1px solid var(--color-divider)',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 8,
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                    <span
                      style={{
                        fontFamily: 'var(--font-heading)',
                        fontSize: 12.5,
                        fontWeight: 800,
                        letterSpacing: '0.02em',
                        color: 'var(--color-text)',
                        whiteSpace: 'nowrap',
                      }}
                    >
                      Review Queue
                    </span>
                    <button
                      type="button"
                      className="btn btn-ghost btn-icon"
                      style={{ width: 24, height: 24, padding: 0, color: 'var(--color-muted)', fontSize: 14, fontWeight: 700 }}
                      title="Collapse Review Queue («)"
                      aria-label="Collapse review queue"
                      onClick={() => {
                        setQueueOpen(false);
                        setQueueCollapsed(true);
                      }}
                    >
                      «
                    </button>
                  </div>

                  {/* Single-row queue filter: Open | Reviewed + Type selector */}
                  <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                    <div style={{ display: 'flex', gap: 10, flexShrink: 0 }}>
                      <button
                        type="button"
                        onClick={() => setQueueFilter('open')}
                        style={{
                          border: 0,
                          borderBottom: queueFilter !== 'decided' ? '2px solid var(--color-accent)' : '2px solid transparent',
                          background: 'transparent',
                          color: queueFilter !== 'decided' ? 'var(--color-text)' : 'var(--color-muted)',
                          padding: '3px 2px',
                          fontSize: 11.5,
                          fontWeight: queueFilter !== 'decided' ? 700 : 500,
                          whiteSpace: 'nowrap',
                          cursor: 'pointer',
                        }}
                      >
                        Open ({openCount})
                      </button>
                      <button
                        type="button"
                        onClick={() => setQueueFilter('decided')}
                        style={{
                          border: 0,
                          borderBottom: queueFilter === 'decided' ? '2px solid var(--color-accent)' : '2px solid transparent',
                          background: 'transparent',
                          color: queueFilter === 'decided' ? 'var(--color-text)' : 'var(--color-muted)',
                          padding: '3px 2px',
                          fontSize: 11.5,
                          fontWeight: queueFilter === 'decided' ? 700 : 500,
                          whiteSpace: 'nowrap',
                          cursor: 'pointer',
                        }}
                      >
                        Reviewed ({decidedItems.length})
                      </button>
                    </div>

                    <select
                      aria-label="Filter queue by item type"
                      className="input"
                      style={{
                        width: 'auto',
                        minWidth: 0,
                        minHeight: 24,
                        padding: '1px 20px 1px 6px',
                        fontSize: 11,
                        backgroundPosition: 'right 5px center',
                      }}
                      value={queueFilter === 'decided' ? 'open' : queueFilter}
                      onChange={(e) => setQueueFilter(e.target.value as QueueFilter)}
                    >
                      <option value="open">All types</option>
                      <option value="inaudible">Unclear words ({counts.inaudible})</option>
                      <option value="gap">Skipped audio ({counts.gaps})</option>
                      <option value="speaker">Speaker checks ({counts.speakers})</option>
                      <option value="name">Name spellings ({counts.names})</option>
                      <option value="record">Start / end time ({counts.record})</option>
                    </select>
                  </div>

                  {strongNameItems.length > 0 && (
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      style={{ justifyContent: 'center' }}
                      onClick={() => setBulkOpen(true)}
                    >
                      Accept {strongNameItems.length} strong name match(es)
                    </button>
                  )}
                </div>

                <div style={{ flex: 1, minHeight: 0, overflowY: 'auto' }}>
                  {filteredQueue.length === 0 && (
                    <div style={{ padding: 16, fontSize: 12.5, color: 'var(--color-muted)' }}>
                      No items in this view.
                    </div>
                  )}
                  {filteredQueue.map((item) => {
                    const active = item.id === selectedItemId;
                    const pending = item.status === 'pending';
                    const isRejected = item.status === 'rejected';
                    const timeStr =
                      item.start != null
                        ? mmss(item.kind === 'record' && recordStartSec != null ? recordStartSec : item.start)
                        : null;
                    return (
                      <button
                        key={item.id}
                        type="button"
                        className={`ws-q-row ${active ? 'is-selected' : ''} ${!pending ? 'is-resolved' : ''}`}
                        onClick={() => {
                          selectItem(item);
                          setQueueOpen(false);
                        }}
                      >
                        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6, width: '100%', minWidth: 0 }}>
                          <div style={{ display: 'inline-flex', alignItems: 'center', gap: 6, minWidth: 0 }}>
                            <span className="ws-q-kind" data-kind={item.kind}>
                              {TAG_ABBR[item.kind]}
                            </span>
                            {!pending && (
                              <span
                                title={humanStatusWord(item.status)}
                                aria-label={humanStatusWord(item.status)}
                                style={{
                                  display: 'inline-flex',
                                  alignItems: 'center',
                                  fontSize: 11,
                                  fontWeight: 800,
                                  color: isRejected ? 'var(--color-muted)' : 'var(--status-green-fg)',
                                }}
                              >
                                {isRejected ? '✕' : '✓'}
                              </span>
                            )}
                          </div>
                          <span
                            className="tnum"
                            style={{
                              fontSize: 11,
                              color: 'var(--color-muted)',
                              fontFamily: 'var(--font-mono)',
                              whiteSpace: 'nowrap',
                              flexShrink: 0,
                            }}
                          >
                            {timeStr ? `${timeStr} · ` : ''}
                            {item.page_line ?? (item.kind === 'record' ? 'Bounds' : '—')}
                          </span>
                        </div>
                        <div
                          style={{
                            fontSize: 12.5,
                            fontWeight: active ? 700 : 500,
                            lineHeight: 1.35,
                            color: 'var(--color-text)',
                          }}
                          className="ellip ws-q-summary"
                        >
                          {humanItemSummary(
                            item,
                            item.kind === 'record' ? recordStartSec : undefined,
                            item.kind === 'record' ? recordEndSec : undefined
                          )}
                        </div>
                      </button>
                    );
                  })}
                </div>
              </aside>

              {/* Center 25-Line UFM Document */}
              <div className="ws-doc-col">
                {!focusMode && !pagesData.empty_transcript && pageNumbers.length > 0 && (
                  <div className="ws-doc-bar">
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        style={{ padding: '2px 5px' }}
                        disabled={currentPageIdx <= 0}
                        onClick={() => scrollToPage(pageNumbers[currentPageIdx - 1])}
                        title="Previous page"
                        aria-label="Previous page"
                      >
                        <ChevronLeft size={13} />
                      </button>
                      <span className="tnum" style={{ fontWeight: 700 }}>
                        Page {currentPageNum}
                      </span>
                      <span className="tnum" style={{ color: 'var(--color-muted)' }}>
                        of {pagesData.total_pages} · Body p.{pagesData.first_body_page}–{pagesData.last_body_page}
                      </span>
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        style={{ padding: '2px 5px' }}
                        disabled={currentPageIdx >= pageNumbers.length - 1}
                        onClick={() => scrollToPage(pageNumbers[currentPageIdx + 1])}
                        title="Next page"
                        aria-label="Next page"
                      >
                        <ChevronRight size={13} />
                      </button>
                    </div>
                    {openItems.length > 0 && (
                      <button
                        type="button"
                        className="btn btn-ghost btn-sm"
                        style={{ fontSize: 11.5 }}
                        onClick={() => {
                          const curIdx = openItems.findIndex((x) => x.id === selectedItemId);
                          const next = openItems[(curIdx + 1) % openItems.length];
                          if (next) selectItem(next);
                        }}
                      >
                        Next open item →
                      </button>
                    )}
                  </div>
                )}

                <div ref={docRef} className="ws-doc" onScroll={handleDocScroll}>
                  {!job.audio_exists && (
                    <div
                      className="ps-alert"
                      style={{
                        maxWidth: 790,
                        margin: '0 auto 14px',
                        flexDirection: 'row',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: 10,
                        flexWrap: 'wrap',
                      }}
                    >
                      <span style={{ fontWeight: 700 }}>
                        No audio attached — Text &amp; Formatting Mode
                      </span>
                      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={() => {
                            const init: Record<string, string> = {};
                            for (const [k, v] of Object.entries(roster.labels)) init[k] = v;
                            setRosterDrafts(init);
                            setRosterOpen(true);
                          }}
                        >
                          <Users size={12} /> Batch-Rename Speakers
                        </button>
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={() => setSubTab('front')}
                        >
                          2. Cover &amp; Rules
                        </button>
                        <a className="btn btn-secondary btn-sm" href={api.exportUrl(jobId, 'docx')} download>
                          <Download size={12} /> DOCX
                        </a>
                        <a className="btn btn-primary btn-sm" href={api.exportUrl(jobId, 'pdf')} download>
                          <Download size={12} /> PDF
                        </a>
                      </div>
                    </div>
                  )}

                  {pagesData.alignment === 'stale' && job.audio_exists && (
                    <div
                      className="ps-alert"
                      style={{
                        maxWidth: 790,
                        margin: '0 auto 14px',
                        flexDirection: 'row',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: 10,
                      }}
                    >
                      <span>
                        Audio-to-line alignment is rebuilding after recent edits so timestamps stay accurate.
                      </span>
                      <button
                        type="button"
                        className="btn btn-secondary btn-sm"
                        onClick={() => api.runStage(jobId, 'align', []).then(() => loadAll())}
                      >
                        Re-align now
                      </button>
                    </div>
                  )}

                  <div className="ufm-host">
                    {pagesData.empty_transcript && (
                      <div className="ufm-sheet-frame">
                        <div className="ufm-sheet-inner" style={{ textAlign: 'center', padding: '44px 28px' }}>
                          <h4 style={{ margin: '0 0 8px' }}>No transcript lines yet</h4>
                          <p style={{ margin: 0, fontSize: 13, color: 'var(--color-muted)' }}>
                            Use + New job to attach audio or raw transcript files and automatically generate speaker-named pages.
                          </p>
                        </div>
                      </div>
                    )}
                    {pagesData.pages.map((pg) => {
                      const seenItemTags = new Set<string>();
                      return (
                        <div
                          key={pg.page}
                          ref={(el) => {
                            sheetRefs.current[pg.page] = el;
                          }}
                          className={`ufm-sheet-frame is-jur-${pagesData.jurisdiction?.id ?? job.jurisdiction ?? 'texas_ufm'}`}
                        >
                          <div className="ufm-sheet-inner">
                            <div className="ufm-folio">
                              <span className="ufm-folio-kind">
                                {pg.page < pagesData.first_body_page
                                  ? 'Front & Index'
                                  : pg.page > pagesData.last_body_page
                                    ? 'Certificate'
                                    : `${pagesData.jurisdiction?.label ?? 'Official Record · UFM 55'} · ${pagesData.proceeding_type?.label ?? 'Court Hearing'}`}
                              </span>
                              <span className="ufm-folio-num tnum">Page {pg.page}</span>
                            </div>
                            <div
                              className="ufm"
                              style={{ '--ufm-cols': `${pagesData.width ?? 56}ch` } as React.CSSProperties}
                            >
                              {pg.lines.map((ln, idx) => {
                                const key = `p${pg.page}:${ln.n}`;
                                const prevLn = idx > 0 ? pg.lines[idx - 1] : null;
                                const isSelectedLine =
                                  (selectedLineId && ln.src === selectedLineId) ||
                                  (selectedItem?.page_line === key);
                                const isFlaggedLine = (ln.items ?? []).some(
                                  (id) => itemsById.get(id)?.status === 'pending'
                                );
                                const isPlayingLine = playing && playingPageKey === key;
                                const offRecord =
                                  recordStartSec != null &&
                                  ln.start != null &&
                                  (ln.start < recordStartSec - 0.5 ||
                                    (recordEndSec != null && ln.start > recordEndSec + 0.5));

                                const showStartMarker =
                                  recordStartSec != null &&
                                  ln.start != null &&
                                  ln.start >= recordStartSec - 1 &&
                                  (prevLn?.start == null || prevLn.start < recordStartSec - 1);
                                const showEndMarker =
                                  recordEndSec != null &&
                                  ln.start != null &&
                                  ln.start >= recordEndSec &&
                                  (prevLn?.start == null || prevLn.start < recordEndSec);

                                const firstTagIds = (ln.items ?? []).filter((id) => {
                                  if (seenItemTags.has(id)) return false;
                                  seenItemTags.add(id);
                                  return true;
                                });

                                return (
                                  <React.Fragment key={key}>
                                    {showStartMarker && (
                                      <div className="ps-record-rule">
                                        <span>ON RECORD</span>
                                        <span className="tnum">{mmss(recordStartSec)}</span>
                                      </div>
                                    )}
                                    {showEndMarker && (
                                      <div className="ps-record-rule is-end">
                                        <span>RECORD END</span>
                                        <span className="tnum">{mmss(recordEndSec)}</span>
                                      </div>
                                    )}
                                    <div
                                      ref={(el) => {
                                        lineRefs.current[key] = el;
                                      }}
                                      className={`ufm-line ${isSelectedLine ? 'is-active' : ''} ${
                                        isFlaggedLine ? 'is-flagged' : ''
                                      } ${isPlayingLine ? 'is-playing' : ''} ${offRecord ? 'is-offrecord' : ''}`}
                                      onClick={() => {
                                        setVisiblePage(pg.page);
                                        if (ln.src) {
                                          setSelectedLineId(ln.src);
                                          setInspOpen(true);
                                        }
                                        if (ln.start != null && audioRef.current) {
                                          audioRef.current.currentTime = ln.start;
                                          setCurrentTime(ln.start);
                                        }
                                        const linkedId = ln.items?.[0];
                                        if (linkedId) {
                                          setSelectedItemId(linkedId);
                                        }
                                      }}
                                    >
                                      <span className="ln tnum">{ln.n}</span>
                                      <span className="tx">{ln.text}</span>
                                      <span style={{ display: 'flex', gap: 4, flexShrink: 0 }}>
                                        {firstTagIds.map((id) => {
                                          const it = itemsById.get(id);
                                          const isPending = it?.status === 'pending';
                                          return (
                                            <button
                                              key={id}
                                              type="button"
                                              className={`ufm-line-tag ${isPending ? 'is-open' : 'is-done'}`}
                                              onClick={(e) => {
                                                e.stopPropagation();
                                                if (it) selectItem(it);
                                              }}
                                            >
                                              {it ? TAG_ABBR[it.kind] : id.slice(0, 3)}
                                            </button>
                                          );
                                        })}
                                      </span>
                                    </div>
                                  </React.Fragment>
                                );
                              })}
                            </div>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              </div>

              {/* Right Inspector */}
              <aside className="ws-insp">
                <div
                  style={{
                    padding: '10px 14px',
                    borderBottom: '2px solid var(--color-rule)',
                    display: 'flex',
                    alignItems: 'center',
                    justifyContent: 'space-between',
                    gap: 8,
                  }}
                >
                  <div style={{ minWidth: 0 }}>
                    <div className="ps-kicker" style={{ color: 'var(--color-muted)' }}>
                      Selected Spot and Line Editor
                    </div>
                    <div className="ellip" style={{ fontWeight: 700, fontSize: 13.5 }}>
                      {selectedItem ? KIND_HUMAN_TITLE[selectedItem.kind] : 'Selected Transcript Line'}
                    </div>
                  </div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 4, flexShrink: 0 }}>
                    <InfoPopover
                      align="right"
                      buttonLabel="Help"
                      title="How to Review a Flagged Spot"
                      summary="When you click an item on the left (or a highlighted line on the page), use these buttons:"
                      items={[
                        {
                          term: '1. Play Clip (P)',
                          meaning:
                            'Plays the exact 5-second audio recording around this line so you can hear what was said.',
                        },
                        {
                          term: '2. Accept Suggestion (A)',
                          meaning:
                            'Approves the computer\'s suggested words or speaker and jumps to the next item.',
                        },
                        {
                          term: '3. Edit Words / Speaker (E)',
                          meaning:
                            'Opens a text box so you can type the exact words you heard or pick a different speaker.',
                        },
                        {
                          term: '4. Nothing Missing / Keep As-Is (K)',
                          meaning:
                            'Leaves the line unchanged (for example, if a flagged audio gap was just coughing or shuffling papers).',
                        },
                      ]}
                    />
                    {filteredQueue.length > 1 && (
                      <div style={{ display: 'inline-flex', alignItems: 'center', gap: 3 }}>
                        <button
                          type="button"
                          className="btn btn-secondary btn-icon"
                          style={{ width: 26, height: 26 }}
                          title="Previous queue item (Arrow Up)"
                          aria-label="Previous queue item"
                          onClick={() => {
                            const idx = filteredQueue.findIndex((x) => x.id === selectedItemId);
                            const prev = filteredQueue[(idx - 1 + filteredQueue.length) % filteredQueue.length];
                            if (prev) selectItem(prev);
                          }}
                        >
                          <ChevronUp size={13} />
                        </button>
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          style={{ height: 26, padding: '0 6px', fontSize: 11 }}
                          title="Next queue item (J or Arrow Down)"
                          aria-label="Next queue item"
                          onClick={() => {
                            const idx = filteredQueue.findIndex((x) => x.id === selectedItemId);
                            const next = filteredQueue[(idx + 1) % filteredQueue.length];
                            if (next) selectItem(next);
                          }}
                        >
                          <ChevronDown size={13} /> <kbd className="ps-kbd">J</kbd>
                        </button>
                      </div>
                    )}
                    <button
                      type="button"
                      className="btn btn-secondary btn-icon ws-insp-close"
                      onClick={() => setInspOpen(false)}
                      aria-label="Close inspector"
                    >
                      <PanelRightClose size={16} />
                    </button>
                  </div>
                </div>

                <div style={{ padding: '14px', display: 'flex', flexDirection: 'column', gap: 16 }}>
                  {actionErr && (
                    <div className="ps-alert is-accent">
                      {actionErr}
                    </div>
                  )}

                  {!selectedItem && !activeSourceLine && (
                    <div
                      className="ps-empty-state"
                      style={{
                        padding: '18px 14px',
                        textAlign: 'left',
                        alignItems: 'flex-start',
                        gap: 6,
                      }}
                    >
                      <div className="ps-empty-state-title" style={{ fontSize: 13 }}>
                        No line or review item selected
                      </div>
                      <div className="ps-empty-state-body" style={{ fontSize: 12, lineHeight: 1.5 }}>
                        Select any transcript line or flag to inspect timestamps, confidence, and speaker attribution.
                      </div>
                    </div>
                  )}

                  {selectedItem && (
                    <>
                      {/* Metadata & Clip Play */}
                      <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, flexWrap: 'wrap' }}>
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                            <b className="tnum" style={{ fontSize: 13 }}>
                              {selectedItem.page_line ?? (selectedItem.kind === 'record' ? 'Record boundary' : 'Hearing-wide')}
                            </b>
                            <StatusLabel
                              tone={selectedItem.status === 'pending' ? 'warning' : 'success'}
                              label={humanStatusWord(selectedItem.status)}
                            />
                          </div>
                          {(selectedItem.kind === 'record'
                            ? (recordStartSec ?? selectedItem.start) != null
                            : selectedItem.start != null) && (
                            <div className="tnum" style={{ fontSize: 12, color: 'var(--color-muted)' }}>
                              {(() => {
                                const cs = selectedItem.kind === 'record' ? (recordStartSec ?? selectedItem.start) : selectedItem.start;
                                const ce = selectedItem.kind === 'record' ? (recordEndSec ?? selectedItem.end) : selectedItem.end;
                                return `Clip ${mmss(cs)}${ce != null ? ` – ${mmss(ce)}` : ''}`;
                              })()}
                            </div>
                          )}
                        </div>
                        <button
                          type="button"
                          className="btn btn-ink btn-sm"
                          disabled={!job.audio || selectedItem.start == null}
                          title="Play audio clip (P)"
                          onClick={() => playContextClip(selectedItem)}
                        >
                          <Play size={13} /> Play clip <kbd className="ps-kbd">P</kbd>
                        </button>
                      </div>

                      {needsListen && (
                        <div className="ps-alert is-accent">
                          <span>
                            <b>Listen first:</b> Click <b>Play clip</b> (or press <kbd className="ps-kbd">P</kbd>) to hear this audio spot once before clicking Accept.
                          </span>
                        </div>
                      )}

                      {/* ABOVE THE FOLD: Inline Item Edit Box */}
                      {editingItem && (
                        <div
                          style={{
                            border: '1.5px solid var(--color-text)',
                            background: '#ffffff',
                            padding: 12,
                            display: 'flex',
                            flexDirection: 'column',
                            gap: 10,
                          }}
                        >
                          {selectedItem.kind === 'speaker' ? (
                            <>
                              <div className="ps-kicker">Who said this line?</div>
                              {quickSpeakers.length > 0 && (
                                <div className="ws-spk-chips">
                                  {quickSpeakers.map((sp) => (
                                    <button
                                      key={sp.code}
                                      type="button"
                                      className={`ws-spk-chip ${(editText || selectedItem.current) === sp.code ? 'is-current' : ''}`}
                                      onClick={() => setEditText(sp.code)}
                                    >
                                      {sp.label}
                                    </button>
                                  ))}
                                </div>
                              )}
                              <SpeakerPicker
                                value={editText || selectedItem.current || 'U'}
                                options={roster.options}
                                onAdd={roster.addSpeaker}
                                onPick={(code) => setEditText(code)}
                              />
                            </>
                          ) : (
                            <>
                              <div className="ps-kicker">Edit replacement text (55-col UFM check)</div>
                              <div className="ufm-ruler">
                                {RULER_TENS}
                                {'\n'}
                                {RULER_ONES}
                              </div>
                              <textarea
                                className="input ufm-snippet"
                                value={editText}
                                onChange={(e) => setEditText(e.target.value)}
                                rows={3}
                              />
                              <DraftIndicator draft={itemDraft} />
                              <div style={{ fontSize: 11, color: 'var(--color-muted)' }}>
                                Live wrapped line preview:
                              </div>
                              <div
                                className="ufm-snippet"
                                style={{
                                  background: 'var(--color-surface)',
                                  border: '1px solid var(--color-divider)',
                                  padding: '6px 8px',
                                  whiteSpace: 'pre',
                                  overflowX: 'auto',
                                }}
                              >
                                {itemPreviewLines.map((pl, idx) => (
                                  <div key={idx} style={{ color: pl.length > 55 ? 'var(--color-accent-700)' : undefined }}>
                                    {pl}{' '}
                                    <span style={{ opacity: 0.45, fontSize: 10 }}>({pl.length}/55)</span>
                                  </div>
                                ))}
                              </div>
                            </>
                          )}
                          <input
                            className="input"
                            placeholder="Optional audit note"
                            value={editNote}
                            onChange={(e) => setEditNote(e.target.value)}
                          />
                          <div style={{ display: 'flex', gap: 8 }}>
                            <button
                              type="button"
                              className="btn btn-primary btn-sm"
                              disabled={actionBusy}
                              onClick={() => decide(selectedItem, 'edit')}
                            >
                              Save edit
                            </button>
                            <button
                              type="button"
                              className="btn btn-secondary btn-sm"
                              disabled={actionBusy}
                              onClick={() => setEditingItem(false)}
                            >
                              Cancel
                            </button>
                          </div>
                        </div>
                      )}

                      {/* Decision Controls (§2: show 4-action block only when pending) */}
                      {selectedItem.status === 'pending' ? (
                        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: 6 }}>
                          <button
                            type="button"
                            className="btn btn-primary btn-sm"
                            style={{ justifyContent: 'space-between' }}
                            disabled={actionBusy || needsListen || (!selectedItem.proposal && selectedItem.kind !== 'record')}
                            title={!selectedItem.proposal && selectedItem.kind !== 'record' ? 'No automatic suggestion for this spot — click Edit to type the words or Keep As-Is.' : 'Approve the suggested fix (Shortcut: A)'}
                            onClick={() => decide(selectedItem, 'accept')}
                          >
                            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}><Check size={14} /> Accept Fix</span>
                            <kbd className="ps-kbd">A</kbd>
                          </button>
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            style={{ justifyContent: 'space-between' }}
                            disabled={actionBusy}
                            title="Type your own words or pick a different speaker (Shortcut: E)"
                            onClick={() => setEditingItem((v) => !v)}
                          >
                            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}><Edit3 size={14} /> Edit Words</span>
                            <kbd className="ps-kbd">E</kbd>
                          </button>
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            style={{ justifyContent: 'space-between' }}
                            disabled={actionBusy}
                            title="Leave the current line as-is without changes (Shortcut: K)"
                            onClick={() => decide(selectedItem, 'keep')}
                          >
                            <span>{selectedItem.kind === 'gap' && !selectedItem.proposal ? 'Nothing Missing' : 'Keep As-Is'}</span>
                            <kbd className="ps-kbd">K</kbd>
                          </button>
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            style={{ justifyContent: 'space-between' }}
                            disabled={actionBusy}
                            title="Dismiss this suggestion (Shortcut: R)"
                            onClick={() => decide(selectedItem, 'reject')}
                          >
                            <span style={{ display: 'inline-flex', alignItems: 'center', gap: 5 }}><X size={14} /> Dismiss</span>
                            <kbd className="ps-kbd">R</kbd>
                          </button>
                        </div>
                      ) : (
                        <div
                          className="ps-section-hair"
                          style={{
                            flexDirection: 'row',
                            alignItems: 'center',
                            justifyContent: 'space-between',
                            paddingTop: 10,
                          }}
                        >
                          <StatusLabel
                            tone="success"
                            label={humanStatusWord(selectedItem.status)}
                          />
                          <button
                            type="button"
                            className="btn btn-secondary btn-sm"
                            disabled={actionBusy}
                            title="Change decision (E)"
                            onClick={() => setEditingItem((v) => !v)}
                          >
                            <Edit3 size={12} /> {editingItem ? 'Close edit' : 'Change'} <kbd className="ps-kbd">E</kbd>
                          </button>
                        </div>
                      )}

                      {/* Proposal & Evidence Section */}
                      <div className="ps-section">
                        <div className="ps-kicker">
                          {selectedItem.kind === 'record' ? 'On-record start & end time' : "Computer's suggestion & audio details"}
                        </div>
                        {selectedItem.kind !== 'record' && (
                          <div style={{ fontWeight: 700, fontSize: 13 }}>{humanItemSummary(selectedItem)}</div>
                        )}

                        {selectedItem.kind === 'inaudible' && (() => {
                          const propFill =
                            typeof selectedItem.proposal?.fill === 'string'
                              ? selectedItem.proposal.fill
                              : typeof selectedItem.proposal?.text === 'string'
                                ? selectedItem.proposal.text
                                : null;
                          const evDecodes = Array.isArray(selectedItem.evidence?.decodes)
                            ? (selectedItem.evidence.decodes as Array<{ model?: string; gain?: string; text?: string }>)
                            : [];
                          const agreement = selectedItem.evidence?.agreement as
                            | { agree?: number; of?: number }
                            | undefined;
                          return (
                            <>
                              {propFill && (
                                <div
                                  className="ufm-snippet"
                                  style={{
                                    background: 'var(--color-surface)',
                                    border: '1px solid var(--color-divider)',
                                    padding: '6px 8px',
                                    whiteSpace: 'pre-wrap',
                                  }}
                                >
                                  {propFill}
                                </div>
                              )}
                              {evDecodes.length > 0 && (
                                <div style={{ fontSize: 12, display: 'flex', flexDirection: 'column', gap: 4 }}>
                                  <span style={{ color: 'var(--color-muted)' }}>
                                    Listening passes that heard the same words:{' '}
                                    {agreement ? `${agreement.agree ?? '?'} of ${agreement.of ?? evDecodes.length}` : `${evDecodes.length} passes`}
                                  </span>
                                  {evDecodes.map((d, idx) => (
                                    <div
                                      key={idx}
                                      className="ufm-snippet"
                                      style={{
                                        fontSize: 12,
                                        padding: '4px 8px',
                                        border: '1px solid var(--color-divider)',
                                        whiteSpace: 'pre-wrap',
                                      }}
                                    >
                                      <b>Pass #{idx + 1} ({d.gain === 'agc' ? 'Auto-Level' : d.gain === 'x8' ? 'Loud Boost ×8' : 'Original'}):</b> {d.text ?? ''}
                                    </div>
                                  ))}
                                </div>
                              )}
                            </>
                          );
                        })()}

                        {selectedItem.kind === 'speaker' && (() => {
                          const rawScores = selectedItem.evidence?.scores ?? selectedItem.proposal?.top;
                          const candidates: Array<[string, string, number]> = Array.isArray(rawScores)
                            ? (rawScores as [string, string, number][])
                            : rawScores && typeof rawScores === 'object'
                              ? Object.entries(rawScores as Record<string, number>).map(([k, v]) => [k, k, Number(v)])
                              : [];
                          return (
                            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                              <div style={{ fontSize: 12.5 }}>
                                Current speaker: <b>{selectedItem.current ?? '?'}</b> → Suggested speaker:{' '}
                                <b>{selectedItem.suggested ?? '?'}</b>
                                {selectedItem.suggested_name ? ` (${selectedItem.suggested_name})` : ''}
                              </div>
                              {candidates.length > 0 && (
                                <>
                                  <div style={{ fontSize: 11.5, color: 'var(--color-muted)' }}>
                                    Closest matching voices in this recording
                                  </div>
                                  {candidates.map(([code, name, score], idx) => {
                                    const pct = Math.min(100, Math.max(0, Number(score) * 100));
                                    return (
                                      <div key={idx} style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
                                        <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12 }}>
                                          <span>
                                            <b>{code}</b>{name && name !== code ? ` · ${name}` : ''}
                                          </span>
                                          <b className="tnum">{pct.toFixed(1)}%</b>
                                        </div>
                                        <div className="ps-bar-row">
                                          <div className={`ps-bar ${idx === 0 ? 'is-accent' : ''}`}>
                                            <span style={{ width: `${pct}%` }} />
                                          </div>
                                        </div>
                                      </div>
                                    );
                                  })}
                                </>
                              )}
                            </div>
                          );
                        })()}

                        {selectedItem.kind === 'gap' && (
                          <div style={{ fontSize: 12.5 }}>
                            Recovered text:{' '}
                            <span className="ufm-snippet" style={{ fontSize: 12.5 }}>
                              {selectedItem.found ||
                                (selectedItem.proposal?.text as string | undefined) ||
                                '(silence / no words)'}
                            </span>
                          </div>
                        )}

                        {selectedItem.kind === 'name' && (
                          <div style={{ fontSize: 12.5, display: 'flex', flexDirection: 'column', gap: 4 }}>
                            <span>
                              Found: <b>{String(selectedItem.evidence?.found ?? '—')}</b> → Preferred:{' '}
                              <b>{String(selectedItem.evidence?.preferred ?? selectedItem.proposal?.preferred ?? '—')}</b>
                            </span>
                            {typeof selectedItem.proposal?.text === 'string' && (
                              <div
                                className="ufm-snippet"
                                style={{
                                  background: 'var(--color-surface)',
                                  padding: '4px 8px',
                                  border: '1px solid var(--color-divider)',
                                }}
                              >
                                {selectedItem.proposal.text}
                              </div>
                            )}
                          </div>
                        )}

                        {selectedItem.kind === 'record' && (() => {
                          const propStart = selectedItem.proposal?.start != null ? Number(selectedItem.proposal.start) : null;
                          const propEnd = selectedItem.proposal?.end != null ? Number(selectedItem.proposal.end) : null;
                          const activeStart = recordStartSec ?? propStart;
                          const activeEnd = recordEndSec ?? propEnd;
                          const defaultStartStr = activeStart != null ? mmss(activeStart) : '';
                          const defaultEndStr = activeEnd != null ? mmss(activeEnd) : '';
                          const dirty =
                            recStartInput.trim() !== defaultStartStr ||
                            recEndInput.trim() !== defaultEndStr ||
                            !job.record_confirmed;
                          const maxDur = job.duration_s ?? 86400;
                          const differsFromProposal =
                            propStart != null &&
                            (recordStartSec == null ||
                              Math.abs(recordStartSec - propStart) >= 1 ||
                              (propEnd != null && (recordEndSec == null || Math.abs(recordEndSec - propEnd) >= 1)));
                          const submitBounds = async () => {
                            const s = parseTimecodeSec(recStartInput);
                            const e = recEndInput.trim() ? parseTimecodeSec(recEndInput) : null;
                            if (s == null) {
                              setRecBoundsErr('Enter Start as mm:ss (e.g. 0:12) or seconds.');
                              return;
                            }
                            if (recEndInput.trim() && e == null) {
                              setRecBoundsErr('Enter End as mm:ss (e.g. 1:51) or leave blank.');
                              return;
                            }
                            if (e != null && e <= s) {
                              setRecBoundsErr('End timecode must be after Start.');
                              return;
                            }
                            setRecBoundsErr(null);
                            await handleCommitRecord(
                              Math.min(maxDur, s),
                              e != null ? Math.min(maxDur, e) : null
                            );
                          };
                          const recChoices = Array.isArray(selectedItem.evidence?.choices)
                            ? (selectedItem.evidence.choices as Array<{ start: number; text?: string; this_case?: boolean }>)
                            : [];
                          return (
                            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                              {selectedItem.notice && (
                                <div className="ps-alert is-accent" role="note" style={{ fontSize: 12 }}>
                                  {selectedItem.notice}
                                </div>
                              )}
                              {recChoices.length > 0 && (
                                <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }} aria-label="Case calls heard">
                                  {recChoices.map((ch) => (
                                    <button
                                      key={ch.start}
                                      type="button"
                                      className="btn btn-secondary btn-sm"
                                      style={{ justifyContent: 'flex-start', textAlign: 'left', whiteSpace: 'normal', height: 'auto', padding: '4px 8px' }}
                                      title="Put this time in Start; listen first, then Apply"
                                      onClick={() => {
                                        setRecStartInput(mmss(ch.start));
                                        setRecBoundsErr(null);
                                      }}
                                    >
                                      <span className="tnum" style={{ fontWeight: 700, marginRight: 6 }}>{mmss(ch.start)}</span>
                                      <span style={{ color: 'var(--color-muted)' }}>{(ch.text ?? '').slice(0, 90)}</span>
                                    </button>
                                  ))}
                                </div>
                              )}
                              <div className="ws-bounds-grid">
                                <label className="ws-bounds-field">
                                  <span>Start</span>
                                  <input
                                    type="text"
                                    className="input tnum"
                                    style={{ minHeight: 30, padding: '4px 8px', fontSize: 12.5, fontFamily: 'var(--font-mono)' }}
                                    value={recStartInput}
                                    placeholder="0:00"
                                    aria-label="Record start timecode"
                                    onChange={(ev) => {
                                      setRecStartInput(ev.target.value);
                                      setRecBoundsErr(null);
                                    }}
                                    onKeyDown={(ev) => {
                                      if (ev.key === 'Enter') {
                                        ev.preventDefault();
                                        void submitBounds();
                                      }
                                    }}
                                  />
                                </label>
                                <label className="ws-bounds-field">
                                  <span>End</span>
                                  <input
                                    type="text"
                                    className="input tnum"
                                    style={{ minHeight: 30, padding: '4px 8px', fontSize: 12.5, fontFamily: 'var(--font-mono)' }}
                                    value={recEndInput}
                                    placeholder="End"
                                    aria-label="Record end timecode"
                                    onChange={(ev) => {
                                      setRecEndInput(ev.target.value);
                                      setRecBoundsErr(null);
                                    }}
                                    onKeyDown={(ev) => {
                                      if (ev.key === 'Enter') {
                                        ev.preventDefault();
                                        void submitBounds();
                                      }
                                    }}
                                  />
                                </label>
                                <button
                                  type="button"
                                  className={dirty ? 'btn btn-ink btn-sm' : 'btn btn-secondary btn-sm'}
                                  style={{ height: 30 }}
                                  disabled={!dirty || actionBusy}
                                  onClick={() => void submitBounds()}
                                >
                                  Apply
                                </button>
                              </div>
                              {recBoundsErr && (
                                <div style={{ fontSize: 11.5, color: 'var(--color-accent-700)' }}>{recBoundsErr}</div>
                              )}
                              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, fontSize: 11.5, color: 'var(--color-muted)', flexWrap: 'wrap' }}>
                                <span>
                                  {job.record_confirmed ? 'Synced with waveform markers' : 'Pending confirmation'}
                                </span>
                                {differsFromProposal && propStart != null && (
                                  <button
                                    type="button"
                                    className="btn btn-ghost btn-sm"
                                    style={{ padding: '1px 4px', fontSize: 11 }}
                                    onClick={() => handleCommitRecord(propStart, propEnd)}
                                  >
                                    Use detected ({mmss(propStart)}{propEnd != null ? ` – ${mmss(propEnd)}` : ''})
                                  </button>
                                )}
                              </div>
                            </div>
                          );
                        })()}
                      </div>
                    </>
                  )}

                  {/* Source Turn Line Editor */}
                  {activeSourceLine && (
                    <div className="ps-section">
                      <div className="ps-section-head">
                        <div className="ps-kicker" title={activeSourceLine.id}>
                          {humanTurnLabel(activeSourceLine.id)}
                        </div>
                        <button
                          type="button"
                          className="btn btn-secondary btn-sm"
                          onClick={() => setSourceEditOpen((v) => !v)}
                        >
                          {sourceEditOpen ? 'Hide editor' : 'Edit / split / merge'}
                        </button>
                      </div>
                      <div
                        className="ufm-snippet"
                        style={{
                          fontSize: 12.5,
                          whiteSpace: 'pre-wrap',
                          padding: '6px 8px',
                          background: 'var(--color-surface)',
                          border: '1px solid var(--color-divider)',
                        }}
                      >
                        {activeSourceLine.text}
                      </div>
                      {!['N', 'X', 'B', 'S', 'SW', 'WIT', 'EO', 'EA', 'DEO', 'DEA', 'MARK', 'P', '+'].includes(activeSourceLine.code) && (
                        <div className="field" style={{ marginTop: 2, display: 'flex', flexDirection: 'column', gap: 6 }}>
                          <label style={{ marginBottom: 0 }}>Speaker</label>
                          {quickSpeakers.length > 0 && (
                            <div className="ws-spk-chips">
                              {quickSpeakers.map((sp) => (
                                <button
                                  key={sp.code}
                                  type="button"
                                  className={`ws-spk-chip ${activeSourceLine.code === sp.code ? 'is-current' : ''}`}
                                  disabled={actionBusy}
                                  onClick={() => {
                                    if (sp.code !== activeSourceLine.code) applySourceOp('relabel', false, sp.code);
                                  }}
                                >
                                  {sp.label}
                                </button>
                              ))}
                            </div>
                          )}
                          <SpeakerPicker
                            value={activeSourceLine.code}
                            options={roster.options}
                            onAdd={roster.addSpeaker}
                            disabled={actionBusy}
                            onPick={(code) => {
                              if (code !== activeSourceLine.code) applySourceOp('relabel', false, code);
                            }}
                          />
                        </div>
                      )}

                      {sourceEditOpen && (
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 10, marginTop: 4 }}>
                          <div className="ufm-ruler">
                            {RULER_TENS}
                            {'\n'}
                            {RULER_ONES}
                          </div>
                          <textarea
                            className="input ufm-snippet"
                            value={sourceText}
                            onChange={(e) => setSourceText(e.target.value)}
                            rows={3}
                          />
                          <DraftIndicator draft={lineDraft} />
                          <div
                            className="ufm-snippet"
                            style={{
                              background: 'var(--color-surface)',
                              border: '1px solid var(--color-divider)',
                              padding: '6px 8px',
                              whiteSpace: 'pre',
                              overflowX: 'auto',
                            }}
                          >
                            {sourcePreviewLines.map((pl, idx) => (
                              <div key={idx} style={{ color: pl.length > 55 ? 'var(--color-accent-700)' : undefined }}>
                                {pl}{' '}
                                <span style={{ opacity: 0.45, fontSize: 10 }}>({pl.length}/55)</span>
                              </div>
                            ))}
                          </div>

                          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                            <button
                              type="button"
                              className="btn btn-primary btn-sm"
                              disabled={actionBusy}
                              onClick={() => applySourceOp('edit')}
                            >
                              Save line text
                            </button>
                            <button
                              type="button"
                              className="btn btn-secondary btn-sm"
                              disabled={actionBusy}
                              onClick={() => applySourceOp('merge')}
                            >
                              <GitMerge size={13} /> Merge w/ next
                            </button>
                            {undoStack.length > 0 && (
                              <button
                                type="button"
                                className="btn btn-ghost btn-sm"
                                style={{ gap: 4, marginLeft: 'auto' }}
                                disabled={actionBusy}
                                onClick={handleUndo}
                                title={`Undo ${undoStack[undoStack.length - 1].description} (Ctrl+Z)`}
                              >
                                <Undo2 size={12} /> Undo
                              </button>
                            )}
                          </div>

                          <div style={{ display: 'flex', gap: 6, alignItems: 'center', borderTop: '1px solid var(--color-divider)', paddingTop: 8 }}>
                            <span style={{ fontSize: 11.5 }}>Split at char:</span>
                            <input
                              type="number"
                              className="input tnum"
                              style={{ width: 70, minHeight: 28 }}
                              min={1}
                              max={Math.max(1, activeSourceLine.text.length - 1)}
                              value={splitAt}
                              onChange={(e) => setSplitAt(Number(e.target.value))}
                            />
                            <button
                              type="button"
                              className="btn btn-secondary btn-sm"
                              disabled={actionBusy}
                              onClick={() => applySourceOp('split')}
                            >
                              <Scissors size={12} /> Split turn
                            </button>
                          </div>
                        </div>
                      )}
                    </div>
                  )}
                </div>
              </aside>
            </div>

            <AudioDock
              jobId={jobId}
              audioPresent={Boolean(job.audio)}
              durationSec={job.duration_s ?? (recEndMin ? recEndMin * 60 : 120)}
              recordStartSec={recordStartSec}
              recordEndSec={recordEndSec}
              currentTime={currentTime}
              playing={playing}
              follow={follow}
              gain={gain}
              ticks={timelineTicks}
              selectedTickId={selectedItemId}
              onGainChange={setGain}
              onFollowChange={setFollow}
              onTimeChange={setCurrentTime}
              onPlayingChange={setPlaying}
              onCommitRecord={handleCommitRecord}
              onSelectTick={(id) => {
                const it = itemsById.get(id);
                if (it) selectItem(it);
              }}
              clipTrigger={clipTrigger}
              onClipFinished={handleClipFinished}
              audioRef={audioRef}
            />
          </>
        )}

        {subTab === 'front' && (
          <FrontMatterTab
            jobId={jobId}
            onSaved={async () => {
              await loadAll();
              onRefreshJobs?.();
            }}
            onToast={onToast}
          />
        )}

        {subTab === 'index' && (
          <IndexBuilderTab jobId={jobId} onSaved={loadAll} onToast={onToast} />
        )}

        {subTab === 'checks' && (
          <ChecksGateTab
            jobId={jobId}
            job={job}
            gate={gate}
            checks={itemsData.checks}
            versions={job.versions ?? []}
            delivered={job.delivered}
            building={building}
            delivering={delivering}
            onBuild={handleBuild}
            onDeliver={handleDeliver}
            onJumpToPageLine={(pl) => {
              setSubTab('transcript');
              window.setTimeout(() => jumpToPageLine(pl), 80);
            }}
            onOpenQueue={(qf) => {
              setQueueFilter(qf);
              setSubTab('transcript');
            }}
            onRefresh={async () => {
              await loadAll();
              onRefreshJobs?.();
            }}
            onToast={onToast}
          />
        )}

        {subTab === 'audit' && <AuditLogTab jobId={jobId} />}
      </div>

      {/* Bulk Accept Strong NAME Matches Confirmation */}
      <Dialog
        open={bulkOpen}
        onClose={() => setBulkOpen(false)}
        title={`Accept ${strongNameItems.length} strong NAME match(es)?`}
        footer={
          <>
            <button type="button" className="btn btn-secondary" onClick={() => setBulkOpen(false)}>
              Cancel
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={actionBusy}
              onClick={handleBulkAccept}
            >
              Accept {strongNameItems.length} item(s)
            </button>
          </>
        }
      >
        <p style={{ margin: '0 0 8px' }}>
          This applies high-confidence speaker name identifications and writes each change individually
          to the audit log.
        </p>
        <ul style={{ margin: 0, paddingLeft: 18, fontSize: 13 }}>
          {strongNameItems.map((it) => (
            <li key={it.id}>
              <b>{it.id}</b> ({it.page_line}) — {it.summary}
            </li>
          ))}
        </ul>
      </Dialog>

      {/* Protected Disfluency / Punctuation Guardrail Confirmation */}
      <Dialog
        open={Boolean(protectedConfirm)}
        onClose={() => setProtectedConfirm(null)}
        title="Protected transcript element"
        footer={
          <>
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => setProtectedConfirm(null)}
            >
              Cancel
            </button>
            <button
              type="button"
              className="btn btn-primary"
              onClick={async () => {
                const fn = protectedConfirm?.onConfirm;
                setProtectedConfirm(null);
                if (fn) await fn();
              }}
            >
              <AlertTriangle size={14} /> Confirm protected change
            </button>
          </>
        }
      >
        <p style={{ margin: 0 }}>{protectedConfirm?.message}</p>
      </Dialog>

      {/* Expected names for the speech recognizer (E-2) */}
      <Dialog
        open={namesOpen}
        onClose={() => setNamesOpen(false)}
        title="Expected names for the speech recognizer"
        width={760}
        footer={
          <button type="button" className="btn btn-secondary" onClick={() => setNamesOpen(false)}>
            Close
          </button>
        }
      >
        {namesOpen && <ExpectedNamesPanel jobId={jobId} onToast={onToast} onChanged={() => onRefreshJobs?.()} />}
      </Dialog>

      {/* Batch-Rename Case Speaker Roster Dialog */}
      <Dialog
        open={rosterOpen}
        onClose={() => !rosterBusy && setRosterOpen(false)}
        title="Case Speaker Roster — Batch Rename"
        width={620}
        footer={
          <>
            <button type="button" className="btn btn-secondary" onClick={() => setRosterOpen(false)} disabled={rosterBusy}>
              Cancel
            </button>
            <button
              type="button"
              className="btn btn-primary"
              disabled={rosterBusy}
              onClick={async () => {
                setRosterBusy(true);
                try {
                  await api.batchRenameSpeakers(jobId, rosterDrafts);
                  setRosterOpen(false);
                  await loadAll();
                  onRefreshJobs?.();
                  onToast('Batch-renamed Case Speaker Roster across transcript.');
                } catch (e) {
                  onToast(e instanceof ApiError ? e.message : String(e));
                } finally {
                  setRosterBusy(false);
                }
              }}
            >
              {rosterBusy ? 'Applying…' : 'Apply Batch Rename'}
            </button>
          </>
        }
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <p style={{ margin: 0, fontSize: 12.5, color: 'var(--color-muted)' }}>
            Rename extracted speaker tags (<code>SPEAKER 1</code>, <code>S1</code>, etc.) to official roles (<code>THE COURT</code>, <code>THE WITNESS</code>, or attorney names like <code>MS. REYES:</code>).
          </p>
          {Object.keys(roster.labels).length === 0 ? (
            <div style={{ padding: '12px 0', fontSize: 13, color: 'var(--color-muted)' }}>
              No custom/generic speaker tags extracted yet. All lines use standard built-in codes or add speakers inline.
            </div>
          ) : (
            Object.entries(roster.labels).map(([code, currentLabel]) => (
              <div
                key={code}
                style={{
                  display: 'grid',
                  gridTemplateColumns: '90px 1fr 150px',
                  gap: 8,
                  alignItems: 'center',
                }}
              >
                <span className="tnum" style={{ fontWeight: 700, fontSize: 12.5 }}>
                  {code}:
                </span>
                <input
                  className="input"
                  value={rosterDrafts[code] ?? currentLabel}
                  onChange={(e) =>
                    setRosterDrafts((prev) => ({ ...prev, [code]: e.target.value }))
                  }
                  placeholder="e.g. THE COURT: or MS. REYES:"
                />
                <select
                  className="input"
                  value=""
                  onChange={(e) => {
                    if (!e.target.value) return;
                    setRosterDrafts((prev) => ({ ...prev, [code]: e.target.value }));
                  }}
                >
                  <option value="">Role preset…</option>
                  <option value="THE COURT:">THE COURT</option>
                  <option value="THE WITNESS:">THE WITNESS</option>
                  <option value="THE REPORTER:">THE REPORTER</option>
                  <option value="THE DEFENDANT:">THE DEFENDANT</option>
                  <option value="COUNSEL:">COUNSEL</option>
                </select>
              </div>
            ))
          )}
        </div>
      </Dialog>

      {/* Stage Re-run Confirmation */}
      <Dialog
        open={Boolean(stageConfirm)}
        onClose={() => setStageConfirm(null)}
        title={`Re-run stage: ${stageConfirm?.label ?? ''}?`}
        footer={
          <>
            <button type="button" className="btn btn-secondary" onClick={() => setStageConfirm(null)}>
              Cancel
            </button>
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => {
                if (stageConfirm) handleRunStage(stageConfirm, true);
              }}
            >
              Re-run stage
            </button>
          </>
        }
      >
        <p style={{ margin: 0 }}>
          Stage <b>{stageConfirm?.label}</b> already finished.{' '}
          {stageConfirm?.stage === 'draft'
            ? 'Re-running First Draft will attempt to regenerate part files from the raw transcription and may fail or overwrite existing draft turns.'
            : 'Re-running will queue a fresh run on the engine worker without discarding manual edits in your working transcript.'}
        </p>
      </Dialog>
    </div>
  );
};
