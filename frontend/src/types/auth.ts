export type WorkspaceRole = "owner" | "admin" | "member" | "viewer";

export type GitHubConnectionStatus =
  | "not_connected"
  | "connected"
  | "expired";

/** ISO 8601 UTC timestamp string (e.g. "2026-12-23T17:05:12.123456Z"). */
export type ISODateString = string;

export interface UserProfile {
  id: string;
  email: string;
  full_name: string;
  github_connection_status: GitHubConnectionStatus;
  is_active: boolean;
  terms_accepted_at: ISODateString;
  created_at: ISODateString;
}

export interface WorkspaceSummary {
  id: string;
  name: string;
  slug: string;
  is_personal: boolean;
  owner_user_id: string;
  role: WorkspaceRole;
  member_count: number;
  created_at: ISODateString;
  updated_at: ISODateString;
}

export interface WorkspaceMemberItem {
  id: string;
  user_id: string;
  email: string;
  full_name: string;
  role: WorkspaceRole;
  created_at: ISODateString;
}

export interface WorkspaceDetail extends WorkspaceSummary {
  members: WorkspaceMemberItem[];
}

export interface AuthSessionResponse {
  user: UserProfile;
  workspaces: WorkspaceSummary[];
  active_sessions_count: number;
  csrf_token: string;
  message: string;
}

export interface MeResponse {
  user: UserProfile;
  workspaces: WorkspaceSummary[];
  active_sessions_count: number;
  current_session_id: string;
  csrf_token: string;
}

export interface RefreshSessionItem {
  id: string;
  remember_me: boolean;
  ip_address: string | null;
  user_agent: string | null;
  is_current: boolean;
  expires_at: ISODateString;
  last_used_at: ISODateString | null;
  created_at: ISODateString;
}

export interface AuditEventItem {
  id: string;
  event_type: string;
  ip_address: string | null;
  user_agent: string | null;
  details: Record<string, unknown>;
  created_at: ISODateString;
}

export interface MessageResponse {
  status: string;
  message: string;
}

export interface ApiErrorBody {
  error: {
    code: string;
    message: string;
    details?: Record<string, unknown>;
    request_id?: string;
  };
}
