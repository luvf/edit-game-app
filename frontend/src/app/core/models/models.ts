//import {BaseHalModel} from './base.model';

export interface Link {
  href: string;
  templated?: boolean;
  type?: string;
  deprecation?: string;
  name?: string;
  profile?: string;
  title?: string;
  hreflang?: string;
}

export interface HalLinks {
  self: Link;

  [key: string]: Link | undefined;
}

export interface Curies {
  curies?: Link[];
}

type DefaultHalLinks = HalLinks & Curies;

export interface HalEmbedded {
  [key: string]: Partial<BaseHalModel>;
}

export interface BaseHalModel {
  pk: number;
  _links?: HalLinks & Curies;
  _embedded?: HalEmbedded;
}

export interface Team extends BaseHalModel {
  name: string;
  short_name: string;
  image: string;
  slug: string;
  _links?: HalLinks & Curies;
}

export interface TournamentLinks extends HalLinks {
  self: Link;
  games?: Link;
  sync_videos?: Link;
  youtube_update?: Link;
  generate_games?: Link;
  create_game?: Link;
  rendered?: Link;
  source_files?: Link;
  archive_all_games?: Link;
  video_metadatas?: Link;

  videos?: Link;
}

export interface Tournament extends BaseHalModel {
  pk: number;
  name: string;
  short_name?: string;
  date: string;
  place: string;
  JTR: string;
  tugeny_link: string;
  color: string;
  slug: string;
  /** The number of games of the tournament. */
  games_count?: number;
  _links?: TournamentLinks & Curies;
}

export interface VideoMetadataLinks extends HalLinks {
  self: Link;
  tournament?: Link;
  miniature_image?: Link;
  base_image?: Link;
  team1?: Link;
  team2?: Link;
  reset_url?: Link;
  upload_description?: Link;
  upload_miniature?: Link;
  upload_video?: Link;
  set_yt_video?: Link;
  video?: Link;
}

/** The renders on disk, by quality (AV1 counts with its level). */
export interface RenderCounts {
  low: number;
  medium: number;
  high: number;
  youtube: number;
}

/** A YouTube video linked to a VideoMetadata, as the pages show it. */
export interface YtVideoSummary {
  pk: number;
  title: string;
  video_id: string;
  /** The name of its channel. */
  channel: string;
  privacy_status: string;
  scheduled: boolean;
  publication_date: string;
  /** YouTube no longer has it. */
  missing?: boolean;
  is_short?: boolean;
}

export interface VideoMetadata extends BaseHalModel {
  pk: number;
  name: string;
  /**
   * Quality of the render file the thumbnail is taken from (youtube or a
   * high quality). Null when the metadata has no publishable render: the
   * thumbnail editor then refuses it.
   */
  source_quality: string | null;
  /** The files of its render on disk, by quality. */
  renders?: RenderCounts;
  /** The name of the game it publishes, if it has one. */
  game_name?: string | null;
  /** The names of its teams, given with the list. */
  team1_name?: string | null;
  team2_name?: string | null;
  /** The address of its generated thumbnail, null without a thumbnail. */
  miniature_url?: string | null;
  /** The linked YouTube videos, newest first: several = duplicate. */
  yt_videos?: YtVideoSummary[];
  /** pk of the video the publication updates, null without a linked video. */
  yt_target?: number | null;
  /** Old position of the thumbnail, as a fraction of the duration. */
  time_code: number;
  /** Position of the thumbnail in the render, in seconds. Wins over time_code. */
  time_seconds: number | null;
  miniature_x_offset: number;
  miniature_y_offset: number;
  miniature_zoom: number;
  video_name: string;
  description: string;
  publication_date: string;
  _links?: VideoMetadataLinks & Curies;
  _embedded?: HalEmbedded;
}

export interface Yt_VideoLinks extends HalLinks {
  self: Link;
  linked_video?: Link;
}

export interface Yt_Video extends BaseHalModel {
  title: string;
  video_id: string;
  publication_date: string;
  privacy_status: string;
  /** YouTube la publiera a `publication_date`. */
  scheduled?: boolean;
  channel_name?: string;
  _links?: Yt_VideoLinks & Curies;
  _embedded?: HalEmbedded;
}

export interface TmpImage extends BaseHalModel {
  pk: number;
  name: string;
  image: string;
  _links?: HalLinks;
  _embedded?: HalEmbedded;
}

export interface GameLinks extends HalLinks {
  self: Link;
  tournament?: Link;
  team1?: Link;
  team2?: Link;
  cuts?: Link;
  create_cut?: Link;
  generate_proxy?: Link;
  create_archive?: Link;
  ml_cut?: Link;
  video_proxy?: Link;
  archive_video?: Link;
}

/**
 * A game as the page of all games lists it: a flat row, with the links its
 * bulk actions follow.
 */
/**
 * What a game keeps on disk, read on the disk by
 * `GET /api/games/storage/`.
 */
/**
 * The space on disk, in bytes. Original: the rushes present.
 * `other`, for a tournament only: the other files of its folder.
 */
export interface DiskBytes {
  original: number;
  archive: number;
  proxy: number;
  render: number;
  other?: number;
}

export interface GameStorage {
  /** The qualities of the proxy files present: low, medium_av1... */
  proxy_qualities: string[];
  archive: boolean;
  bytes: DiskBytes;
}

/** A tournament's space: its games, then the rest of its folder. */
export interface TournamentStorage {
  bytes: DiskBytes;
}

export interface GameOverview {
  pk: number;
  name: string;
  tournament: string;
  tournament_url: string;
  day_number: number | null;
  team1: string;
  team2: string;
  win_condition: string;
  cuts: number;
  /** Cuts proposed by the model, reviewed or not. */
  ml_cuts: number;
  high_renders: number;
  /** A YouTube render of one of its cuts is on disk. */
  youtube_render: boolean;
  renders: RenderCounts;
  proxy: boolean;
  archive: boolean;
  _links: GameLinks;
}

export interface Game extends BaseHalModel {
  pk: number;
  name: string;
  files: string;
  /** Win condition, as free text, shown on the opening card. */
  condition?: string;
  sets_to_win?: number | null;
  /**
   * Score when the recording starts, for a game already under way: one
   * number per set for each team, the last one being the set in progress.
   */
  start_score?: { team1: number[]; team2: number[] } | null;
  /** Numero de terrain, sur 2 chiffres. */
  field_number?: number;
  /** Numero de jour, sur 1 chiffre. */
  day_number?: number;
  /** Number of the game in the day, on 2 digits. */
  game_number?: number;
  /** Win condition as a short code, like `1a10+2v`: it names the renders. */
  win_condition?: string;
  /** Condition temporelle, en minutes ; null si aucune. */
  time_limit?: number | null;
  /** Start of the game in its first file, in seconds; 0: at the start. */
  source_start?: number;
  /** End of the game in its last file, in seconds; null: to the end. */
  source_end?: number | null;
  json_file: string;
  cuts: string[];
  /** Cut renders in High h265 or High AV1, present on disk. */
  high_renders?: number;
  /** A YouTube render of one of its cuts is on disk. */
  youtube_render?: boolean;
  /** The renders of its cuts on disk, by quality. */
  renders?: RenderCounts;

  _links?: GameLinks;
  _embedded?: HalEmbedded;
}

export interface CutLinks extends HalLinks {
  self: Link;
  render?: Link;
  game?: Link;
  gen_from_file?: Link;
  gen_from_rendered?: Link;
  rendered_video?: Link;
  curves?: Link;
  redecode?: Link;
}

export interface Cut extends BaseHalModel {
  pk: number;
  name: string;
  type_cut: string;
  json_file: string;
  slug: string;
  valid?: boolean;
  /** True when the model left its probability curves on this cut. */
  has_curves?: boolean;
  _links?: CutLinks;
  _embedded?: HalEmbedded;
}

/**
 * The model's three probability curves, thinned for display.
 *
 * `points` is what is returned, `steps` what the file holds: the server
 * reduces `in` and `out` by their maximum, `inside` by its mean.
 */
export interface CutCurves {
  hop: number;
  duration: number;
  points: number;
  steps: number;
  /** Frame rate of the archive, to go from seconds to rush frames. */
  fps?: number | null;
  in: number[];
  out: number[];
  inside: number[];
  /** The thresholds the proposal was decoded with: those of its run. */
  decode?: {
    threshold?: { in?: number; out?: number };
    min_gap?: number;
  };
  run?: string;
}

/**
 * A place to go and look at: a doubtful point, or a rejected candidate.
 *
 * `at` is in archive seconds, `kind` says why (`in_incertain`,
 * `pause_longue`, `out_orphelin`...), `detail` tells it in one line.
 */
export interface CutReviewItem {
  at: number;
  kind: string;
  detail: string;
}

/** The block the model leaves in the cut file: its provenance. */
export interface CutComment {
  generated_by?: string;
  model?: { run?: string; redecoded?: boolean; snapped?: boolean };
  fps?: number;
  /** The thresholds the proposal was decoded with: those of its run. */
  decode?: {
    threshold?: { in?: number; out?: number };
    min_gap?: number;
  };
  stats?: { duration?: number; kept?: number; kept_ratio?: number };
  /** What the model proposed but is not sure of. */
  review?: CutReviewItem[];
  /** What it nearly proposed, and why it did not. */
  rejected?: CutReviewItem[];
  /**
   * What the classifier thinks of each point's winning side, on the same
   * segments as those proposed. A suggestion, never a label: the `point`
   * field of a point is only filled in by a human.
   */
  sides?: CutSideGuess[];
  curves_file?: string;
  curves_hop?: number;
}

/** The side guessed for a point, and the model's confidence. */
export interface CutSideGuess {
  in: number;
  out: number;
  point: 'left' | 'right';
  confidence: number;
}

/** Decoding settings: what is turned when the tool proposes too much or too little. */
export interface DecodeSettings {
  threshold_in: number;
  threshold_out: number;
  min_gap: number;
  snap: boolean;
}

/** Answer of `cuts/{id}/redecode`: what this setting would give. */
export interface RedecodeResponse {
  applied: boolean;
  /** False when the onset envelope is missing: the starts are not snapped. */
  snapped: boolean;
  segments: number;
  points: { in: number; out: number; point?: string }[];
  stats: { kept: number; duration: number; kept_ratio: number };
  review: { at: number; kind: string; detail: string }[];
}

/** Answer of `games/{id}/ml-cut`: the empty cut, and the job that fills it. */
export interface MlCutResponse {
  detail: string;
  cut: Cut;
  render_queue_item_id: number;
  status: string;
  run: string;
}

export type VideoQuality =
  | 'low'
  | 'medium'
  | 'high'
  | 'low_av1'
  | 'medium_av1'
  | 'high_av1'
  | 'youtube'
  | 'archive';

/** Fichiers reellement rendus, indexes par qualite : toutes sont optionnelles. */
export type VideoFiles = Partial<Record<VideoQuality, VideoFile>>;

export interface VideoFile extends BaseHalModel {
  url: string;
  format: string;
  /** Frame rate reelle du fichier, null si non sondee. */
  fps: number | null;
}
export interface VideoLinks extends HalLinks {
  self: Link;
  game?: Link;
  cut?: Link;
}

export interface Video extends BaseHalModel {
  pk: number;
  duration: number;
  owner_type: string;
  files: VideoFiles;
  _links?: VideoLinks;
  _embedded?: HalEmbedded;
}

export interface RenderQueueItemLinks extends HalLinks {
  self: Link;
  run?: Link;
  reset?: Link;
}

export interface RenderQueueItem extends BaseHalModel {
  pk: number;
  cut?: number | null;
  cut_name?: string;
  game?: number | null;
  game_name?: string;
  preset: string;
  metadata: string;
  status: string;
  /** 0 passe en premier, 5 en dernier. */
  priority?: number;
  command?: string;
  error?: string;
  created_at?: string;
  started_at?: string;
  finished_at?: string;
  _links?: RenderQueueItemLinks & Curies;
}

/** What the server expects of an unfinished job. */
export interface JobEstimate {
  /** Its expected duration in seconds, null if nothing allows saying it. */
  seconds: number | null;
  /** `history`: learnt from the last jobs of the same kind; `default` otherwise. */
  basis: 'history' | 'default';
  /** How many jobs of the log make it. */
  samples: number;
  /** The seconds of video it processes, when they are known. */
  footage: number | null;
}

export interface RenderForecast {
  /** The unfinished jobs, in the order the worker will take them. */
  order: number[];
  jobs: Record<string, JobEstimate>;
}

export interface OtherModel extends BaseHalModel {
  [key: string]: string | number | boolean | HalLinks | HalEmbedded | undefined;
}
