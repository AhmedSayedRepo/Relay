export type Json = null | boolean | number | string | Json[] | { [key: string]: Json };

export type Page<T = Record<string, Json>> = {
  items: T[];
  total: number;
  limit: number;
  offset: number;
};

export type Transaction = {
  id: string;
  job_id: string;
  object_id: string;
  device_id: string;
  device_name: string;
  receipt_type: string;
  review_status: string;
  processing_status: string;
  processing_failure: string | null;
  amount: string | null;
  currency: string | null;
  transaction_occurred_at: string | null;
  reference_original: string | null;
  sender_name: string | null;
  recipient_name: string | null;
  suggested_sender: string | null;
  suggested_recipient: string | null;
  status_reason: string | null;
  suggested_amount: string | null;
  similar_to: string | null;
  duplicate_group_id: string | null;
  duplicate_of_candidate_id: string | null;
  duplicate_reason: string | null;
  is_canonical: boolean;
  source_type: string;
  received_at: string;
  folder_at: string | null;
  created_at: string;
  ocr_mean_confidence: number | null;
  sms_verification: string | null;
  sms_source: "bank" | "instapay" | "both" | null;
  image_url: string;
  [key: string]: Json;
};

export type DashboardData = {
  date_from: string;
  date_to: string;
  final_transaction_count: number;
  reviewed_count: number;
  needs_review_count: number; rejected_count?: number;
  duplicate_group_count: number;
  duplicate_candidate_count: number;
  processing_failure_count: number;
  pending_processing_count: number;
  receipt_image_activity: number;
  sms_activity: number;
  hidden_image_count: number;
  bank_sms_received_count: number;
  bank_sms_unused_count?: number;
  bank_sms_unused_totals?: { currency: string; amount: string; transaction_count: number }[];
  bank_sms_received_totals: { currency: string; amount: string; transaction_count: number }[];
  totals_by_currency: { currency: string; amount: string; transaction_count: number }[];
  processing_by_status: { status: string; count: number }[];
  activity_by_source: { source: string; count: number }[];
  transactions_by_device: { device_id: string; device_name: string; count: number; confirmed_count?: number; confirmed_amount?: string | null; sms_verified_count?: number; last_seen_at?: string | null; last_photo_at?: string | null; health?: PhoneHealth | null }[];
  today_totals?: { currency: string; amount: string | null; transaction_count: number }[];
  week_totals?: { currency: string; amount: string | null; transaction_count: number }[];
  auto_confirmed_count?: number;
  manual_confirmed_count?: number;
  sms_by_status?: Record<string, number>;
  review_totals_by_currency?: { currency: string; amount: string; transaction_count: number }[];
};

export type DuplicateGroup = {
  group_id: string;
  canonical_candidate_id: string;
  reference_original: string | null;
  amount: string | null;
  currency: string | null;
  device_name: string;
  group_size: number;
  created_at: string;
  [key: string]: Json;
};

export type Job = {
  id: string;
  status: string;
  failure_code: string | null;
  attempt_count: number;
  max_attempts: number;
  next_attempt_at: string;
  object_id: string;
};

/** Why a receipt phone went quiet (app 0.8.1+): its last silence and current risks. */
export type PhoneGap = { reason: "phone_off" | "force_stopped" | "app_killed" | "no_internet"; detail?: string; at?: string; from?: string; to?: string };
export type PhoneHealth = { gap?: PhoneGap | null; last_crash?: { at: string; error: string } | null; risks?: ("sms_denied" | "instapay_off" | "instapay_disconnected" | "folder_lost" | "battery_restricted" | "battery_low" | "power_save")[]; battery_percent?: number | null; charging?: boolean | null; reported_at?: string | null };

/** One phone's contacts and disconnections on one day (GET /bank-sms/connection). */
export type ConnectionGap = { from: string; to: string; minutes: number; open: boolean; cause: "phone_off" | "force_stopped" | "app_killed" | "no_internet" | "unknown"; detail: string | null; fixes: { cause: string; en: string; ar: string }[] };
export type ConnectionDay = { device_id: string; device_name: string; day: string; sms_phone: boolean; threshold_minutes: number; log_starts: string | null; contacts: number; first_at: string | null; last_at: string | null; gaps: ConnectionGap[] };
