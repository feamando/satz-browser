export type ChatArtifactType =
  | "product_grid"
  | "answer_sources"
  | "comparison_table"
  | "place_list"
  | "clarify_card";

export type ChatArtifactState = "loading" | "partial" | "done" | "error";

export interface ClarifyChipSpec {
  label: string;
  value: string;
  slot?: string;
}

export interface ClarifyQuestionSpec {
  id: string;
  slot: string;
  prompt: string;
  multi?: boolean;
  chips: ClarifyChipSpec[];
}

export interface ClarifyCardArtifactData {
  intent: string;
  noun?: string;
  original_query?: string;
  questions: ClarifyQuestionSpec[];
  just_show_me_label?: string;
  slots?: Record<string, unknown>;
}

export interface AnswerSourceEntry {
  index: number;
  source_id?: string;
  domain: string;
  title: string;
  url: string;
  favicon_url?: string;
  relevance?: string;
  was_read?: boolean;
  trust?: number | null;
}

export interface AnswerSourcesArtifactData {
  summary: string;
  sources: AnswerSourceEntry[];
  unverified_claims?: string[];
}

export interface ComparisonColumnSpec {
  name: string;
  year?: string;
  variant?: string;
  subtitle?: string;
}

export interface ComparisonCellSpec {
  value: string;
  unit?: string;
  source_index?: number | null;
  read_at?: string;
  reason?: string;
}

export interface ComparisonRowSpec {
  criterion: string;
  cells: ComparisonCellSpec[];
}

export interface ComparisonSourceSpec {
  index: number;
  title: string;
  domain: string;
  url: string;
  read_at?: string;
}

export interface ComparisonTableArtifactData {
  is_vehicle?: boolean;
  assumed_year_variant?: boolean;
  criteria?: string[];
  columns: ComparisonColumnSpec[];
  rows: ComparisonRowSpec[];
  sources?: ComparisonSourceSpec[];
}

export interface ProductOfferLink {
  domain: string;
  product_url: string;
  price_text: string;
}

export interface ProductGridItem {
  id?: string;
  title: string;
  brand?: string;
  price_text: string;
  price_amount?: number | null;
  currency?: string;
  original_price_text?: string;
  image_url?: string;
  product_url: string;
  availability?: string;
  color?: string;
  size?: string;
  domain?: string;
  source_url: string;
  captured_at?: string;
  extractor_tier?: string;
  also_at_count?: number;
  also_at_offers?: ProductOfferLink[];
}

export interface ProductGridSourceStatus {
  domain: string;
  url?: string;
  tab_id?: string;
  status: string;
  extractor_tier?: string;
  product_count: number;
  captured_at?: string;
  reason?: string;
  action_hint?: string;
}

export interface ProductRefineFacets {
  colors?: string[];
  sizes?: string[];
  currencies?: string[];
  max_price?: number | null;
}

export interface ProductGridArtifactData {
  query: string;
  normalised_key?: string;
  cache_hit?: boolean;
  products: ProductGridItem[];
  sources: ProductGridSourceStatus[];
  refine_facets?: ProductRefineFacets;
  empty_suggestions?: string[];
}

export interface PlaceListItem {
  name: string;
  address?: string;
  distance_text?: string;
  open_now?: string;
  rating?: number | null;
  rating_source?: string;
  maps_url?: string;
  source_url?: string;
  maps_provider_name?: string;
}

export interface PlaceListArtifactData {
  query: string;
  location?: string;
  has_given_location?: boolean;
  embed_map_tiles?: false;
  maps_provider?: string;
  items: PlaceListItem[];
}

export interface ChatArtifact<T = Record<string, unknown>> {
  id: string;
  type: ChatArtifactType | string;
  schema_version: string;
  state: ChatArtifactState;
  title?: string;
  subtitle?: string;
  error?: string;
  partial_warnings?: string[];
  data: T;
}

export interface ProductRefineFilterState {
  color?: string;
  size?: string;
  maxPrice?: number | null;
}

export interface ArtifactRenderContext {
  msgId: string;
  filterState?: ProductRefineFilterState;
}

export interface ChatArtifactActions {
  onOpenUrlAsTab?: (url: string, title: string, activate?: boolean) => void;
  onSelectTab?: (tabId: string) => void;
  onClickCitation?: (citationIndex: number, sourceId: string | null) => void;
  onClarifyChoice?: (msgId: string, cardId: string, choiceValue: string, choiceLabel?: string) => void;
  onSearchAgainShopping?: (query: string) => void;
  onDismissShopSource?: (msgId: string, artifactId: string, domain: string) => void;
  onSaveSourceToNote?: (payload: { url: string; title: string; quote: string }) => void;
}
