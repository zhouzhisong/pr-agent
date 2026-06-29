"""提交真实代码修改到 fix/store-immutability-and-types 分支，创建 PR。"""
import os
import base64
import httpx

TOKEN = os.environ["GITHUB_TOKEN"]
REPO = "zhouzhisong/ai-react-app"
BRANCH = "fix/store-immutability-and-types"
HEADERS = {
    "Authorization": f"Bearer {TOKEN}",
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
}
BASE = "https://api.github.com"


def b64(content: str) -> str:
    return base64.b64encode(content.encode()).decode()


def api(method, path, **kwargs):
    resp = httpx.request(method, f"{BASE}{path}", headers=HEADERS, timeout=30, trust_env=False, **kwargs)
    print(f"{method} {path} → {resp.status_code}")
    if resp.status_code >= 400:
        print(resp.text[:300])
    return resp


# ---------- 修改后的 chat.ts ----------
# 主要改动：
# 1. 删除 console.log(name)
# 2. 修复 updateLastMessage 的不可变更新
# 3. 修复 PersistStorage 导入方式
# 4. 补全 updateLastMessage updater 类型

CHAT_TS = '''import { create } from "zustand";
import { persist } from "zustand/middleware";
import type { StateStorage } from "zustand/middleware";
import type { ModelType } from "@/types/chat";
import { nanoid } from "nanoid";

export interface Message {
  id: string;
  role: "user" | "assistant";
  content: string;
  timestamp: number;
}

export interface ChatSession {
  id: string;
  title: string;
  model: ModelType;
  messages: Message[];
}

interface ChatStore {
  sessions: ChatSession[];
  currentId: string | null;

  createSession: (name?: string, model?: ModelType) => void;
  switchSession: (id: string) => void;
  deleteSession: (id: string) => void;
  renameSession: (id: string, newTitle: string) => void;
  updateSessionModel: (id: string, model: ModelType) => void;

  addMessage: (
    sessionId: string,
    message: Omit<Message, "id" | "timestamp">
  ) => void;
  clearMessages: (sessionId: string) => void;

  getCurrentSession: () => ChatSession | undefined;
  getSessionMessages: (sessionId: string) => Message[];
  updateLastMessage: (
    sessionId: string,
    updater: (msg: Message) => Message
  ) => void;
  updateMessageContent: (messageId: string, newContent: string) => void;
}

const sanitizeSession = (session: ChatSession): ChatSession => ({
  id: session.id,
  title: session.title || "新的会话",
  model: session.model || ("gpt-3.5-turbo" as ModelType),
  messages: session.messages.map((msg) => ({
    id: msg.id,
    role: msg.role === "user" ? "user" : "assistant",
    content: msg.content || "",
    timestamp: Number(msg.timestamp) || Date.now(),
  })),
});

const customStorage: StateStorage = {
  getItem: (name: string) => {
    try {
      const value = localStorage.getItem(name);
      if (value) {
        const parsed = JSON.parse(value);
        if (parsed.state && Array.isArray(parsed.state.sessions)) {
          parsed.state.sessions = parsed.state.sessions.map((s: ChatSession) =>
            sanitizeSession(s)
          );
        }
        return parsed;
      }
    } catch (error) {
      console.error("Failed to load storage:", error);
      localStorage.removeItem(name);
    }
    return null;
  },
  setItem: (name: string, value: string) => {
    try {
      const parsed = JSON.parse(value);
      const safeValue = {
        ...parsed,
        state: {
          ...parsed.state,
          sessions: parsed.state.sessions.map((s: ChatSession) =>
            sanitizeSession(s)
          ),
        },
      };
      localStorage.setItem(name, JSON.stringify(safeValue));
    } catch (error) {
      console.error("Failed to save storage:", error);
    }
  },
  removeItem: (name: string) => {
    localStorage.removeItem(name);
  },
};

export const useChatStore = create<ChatStore>()(
  persist(
    (set, get) => ({
      sessions: [],
      currentId: null,

      createSession: (
        name = "新的会话",
        model: ModelType = "gpt-3.5-turbo"
      ) => {
        const validModels: ModelType[] = [
          "gpt-3.5-turbo",
          "gpt-4",
          "deepseek-coder",
        ];
        const finalModel = validModels.includes(model)
          ? model
          : "gpt-3.5-turbo";

        const id = `session-${Date.now()}-${Math.floor(Math.random() * 1000)}`;

        const newSession: ChatSession = {
          id,
          title: name.trim() || "新的会话",
          model: finalModel,
          messages: [],
        };

        set((state) => {
          const currentSessions = Array.isArray(state.sessions)
            ? state.sessions
            : [];
          return {
            sessions: [newSession, ...currentSessions],
            currentId: id,
          };
        });
      },

      switchSession: (id) => set({ currentId: id }),

      deleteSession: (id) => {
        set((state) => {
          const currentSessions = Array.isArray(state.sessions)
            ? state.sessions
            : [];
          const filtered = currentSessions.filter((s) => s.id !== id);
          return {
            sessions: filtered,
            currentId: filtered.length > 0 ? filtered[0].id : null,
          };
        });
      },

      renameSession: (id, newTitle) => {
        set((state) => ({
          sessions: state.sessions.map((s) =>
            s.id === id ? { ...s, title: newTitle.trim() || s.title } : s
          ),
        }));
      },

      updateSessionModel: (id, model) => {
        const validModels: ModelType[] = [
          "gpt-3.5-turbo",
          "gpt-4",
          "deepseek-coder",
        ];
        if (!validModels.includes(model)) return;
        set((state) => ({
          sessions: state.sessions.map((s) =>
            s.id === id ? { ...s, model } : s
          ),
        }));
      },

      addMessage: (sessionId, message) => {
        const newMessage: Message = {
          ...message,
          id: `msg-${nanoid()}`,
          timestamp: Date.now(),
        };
        set((state) => ({
          sessions: state.sessions.map((s) =>
            s.id === sessionId
              ? { ...s, messages: [...(s.messages || []), newMessage] }
              : s
          ),
        }));
      },

      clearMessages: (sessionId) => {
        set((state) => ({
          sessions: state.sessions.map((s) =>
            s.id === sessionId ? { ...s, messages: [] } : s
          ),
        }));
      },

      getCurrentSession: () => {
        const { sessions, currentId } = get();
        if (!currentId || !Array.isArray(sessions)) return undefined;
        return sessions.find((s) => s.id === currentId);
      },

      getSessionMessages: (sessionId) => {
        const { sessions } = get();
        if (!Array.isArray(sessions)) return [];
        return sessions.find((s) => s.id === sessionId)?.messages || [];
      },

      // 修复：使用不可变更新，避免直接 mutate session.messages
      updateLastMessage: (sessionId, updater) =>
        set((state) => ({
          sessions: state.sessions.map((s) => {
            if (s.id !== sessionId || s.messages.length === 0) return s;
            const messages = [...s.messages];
            messages[messages.length - 1] = updater(messages[messages.length - 1]);
            return { ...s, messages };
          }),
        })),

      updateMessageContent: (messageId, newContent) => {
        set((state) => ({
          sessions: state.sessions.map((session) => ({
            ...session,
            messages: session.messages.map((msg) =>
              msg.id === messageId ? { ...msg, content: newContent } : msg
            ),
          })),
        }));
      },
    }),
    {
      name: "chat-storage",
      storage: customStorage,
      partialize: (state) => ({
        sessions: state.sessions,
        currentId: state.currentId,
      }),
    }
  )
);
'''

# 获取当前文件 SHA（更新文件需要）
r = api("GET", f"/repos/{REPO}/contents/src/store/chat.ts",
        params={"ref": BRANCH})
file_sha = r.json()["sha"]
print(f"file SHA: {file_sha}")

# 提交修改
r = api("PUT", f"/repos/{REPO}/contents/src/store/chat.ts", json={
    "message": "fix: correct StateStorage import, fix updateLastMessage immutability, remove debug console.log",
    "content": b64(CHAT_TS),
    "sha": file_sha,
    "branch": BRANCH,
})

if r.status_code in (200, 201):
    print("✅ chat.ts committed")
else:
    print("❌ failed")

# 创建 PR
r = api("POST", f"/repos/{REPO}/pulls", json={
    "title": "fix: store immutability and type corrections in chat store",
    "body": "## 问题\n\n1. `PersistStorage` 导入方式错误（default import → named import `StateStorage`）\n2. `updateLastMessage` 直接 mutate `session.messages[lastIndex]`，破坏 Zustand 不可变原则，可能导致状态更新不触发 re-render\n3. `createSession` 中遗留 `console.log(name)` 调试代码\n4. `updateLastMessage` 的 `updater` 参数类型为 `any`，补全为 `(msg: Message) => Message`\n\n## 修复\n\n- 改用 `StateStorage` 具名导入\n- `updateLastMessage` 改为不可变更新（shallow copy messages 数组）\n- 删除 `console.log`\n- 补全 updater 类型签名",
    "head": BRANCH,
    "base": "main",
})

if r.status_code in (200, 201):
    print(f"\n✅ PR 创建成功: {r.json()['html_url']}")
else:
    print("❌ PR 创建失败")
