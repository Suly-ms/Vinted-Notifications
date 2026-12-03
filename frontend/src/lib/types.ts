// Shapes returned by the Flask API (web_ui_plugin/web_ui.py).

export type Status = 'success' | 'warning' | 'error'

export interface Reply {
  status: Status
  message: string
  errors?: string[]
}

export interface User {
  id: number
  username: string
  is_admin: boolean
}

export interface VersionInfo {
  current: string
  latest: string | null
  up_to_date: boolean
  github_url: string
}

export interface SessionInfo {
  user: User | null
  csrf_token: string
  version: VersionInfo
}

export interface Item {
  title: string
  price: string | null
  currency: string
  timestamp: string
  query: string
  url: string | null
  photo_url: string | null
  total: string | null
  notified: boolean
  source: string
  source_label: string
  costs: string | null
}

export interface QueryForm {
  sources: string[]
  domain: string
  search_text: string
  ebay_marketplace: string
  brands: Brand[]
  price_from: string
  price_to: string
  required_words: string
  excluded_words: string
  status_ids: number[]
  seller_countries: string[]
  query_name: string
}

export interface Brand {
  id: number
  title: string
  item_count?: number
}

export interface QuerySummary {
  query_id: number
  display: string
  name: string
  last_found_item: string | null
}

export interface Query extends QuerySummary {
  summary: string
  form: QueryForm
  extra_filters: string[]
}

export interface BuilderOptions {
  domains: { tld: string; country: string; currency: string }[]
  conditions: { id: number; label: string }[]
  seller_countries: { code: string; country: string }[]
  sources: { name: string; label: string; setup_error: string | null }[]
  ebay_marketplaces: { id: string; site: string; country: string; currency: string }[]
  new_form: QueryForm
}

export interface Settings {
  notifications_enabled: boolean
  ntfy_url: string
  ntfy_topic: string
  ntfy_priority: string
  has_ntfy_token: boolean
  ebay_client_id: string
  has_ebay_secret: boolean
  ebay_min_interval: string
  banwords: string[]
  message_template: string
}

export interface SystemConfig {
  items_per_query: string
  query_refresh_delay: string
  ntfy_enabled: boolean
  check_proxies: boolean
  proxy_list: string
  proxy_list_link: string
  user_agents: string
  default_headers: string
}

export interface Account {
  id: number
  username: string
  is_admin: boolean
  created_at: string
  queries: number
}

export interface LogEntry {
  timestamp: string
  module: string
  level: string
  message: string
}
