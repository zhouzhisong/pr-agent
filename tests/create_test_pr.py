"""
自动在 GitHub 仓库创建测试 PR：
1. 确保 main 分支有初始文件
2. 创建 feature 分支
3. 提交包含前端反模式的测试文件
4. 创建 PR
"""
import os
import httpx
import base64
import json

TOKEN = os.environ["GITHUB_TOKEN"]
REPO = "zhouzhisong/ai-react-app"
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


# 1. 获取或创建 main 分支的初始 commit
r = api("GET", f"/repos/{REPO}/git/ref/heads/main")
if r.status_code in (404, 409) or "object" not in r.json():
    # 仓库是空的，先创建初始文件初始化 main 分支
    r = api("PUT", f"/repos/{REPO}/contents/README.md", json={
        "message": "init: initial commit",
        "content": b64("# PR Agent Test\n\nThis repo is used to test the PR Review Agent.\n"),
    })
    main_sha = r.json()["commit"]["sha"]
else:
    main_sha = r.json()["object"]["sha"]

print(f"main SHA: {main_sha}")

# 2. 创建 feature 分支
api("POST", f"/repos/{REPO}/git/refs", json={
    "ref": "refs/heads/feature/add-user-profile",
    "sha": main_sha,
})

# 3. 提交包含前端反模式的文件
BAD_CODE = '''\
import React from 'react';

// TODO: 这里需要优化
const API_URL = 'https://api.production.example.com/v1/users';

export function UserProfile({ userId }) {
  const [user, setUser] = React.useState(null);

  React.useEffect(() => {
    // 缺少 try/catch
    const data = await fetchUser(userId);
    setUser(data);
    console.log('user loaded', data);
  }, [userId]);

  if (!user) return null;

  return (
    <div>
      <img src={user.avatar} className="avatar" />
      <h2>{user.name}</h2>
      <button onClick={() => setUser(null)}>重置</button>
      <div style={{ marginTop: 24 }}>
        {user.posts.map(post => (
          <div key={post.id}>{post.title}</div>
        ))}
      </div>
    </div>
  );
}
'''

# 获取当前分支最新 commit tree
r = api("GET", f"/repos/{REPO}/git/ref/heads/feature/add-user-profile")
branch_sha = r.json()["object"]["sha"]

r = api("GET", f"/repos/{REPO}/git/commits/{branch_sha}")
tree_sha = r.json()["tree"]["sha"]

# 创建 blob
r = api("POST", f"/repos/{REPO}/git/blobs", json={
    "content": BAD_CODE,
    "encoding": "utf-8",
})
blob_sha = r.json()["sha"]

# 创建 tree
r = api("POST", f"/repos/{REPO}/git/trees", json={
    "base_tree": tree_sha,
    "tree": [{
        "path": "src/components/UserProfile.tsx",
        "mode": "100644",
        "type": "blob",
        "sha": blob_sha,
    }],
})
new_tree_sha = r.json()["sha"]

# 创建 commit
r = api("POST", f"/repos/{REPO}/git/commits", json={
    "message": "feat: add UserProfile component",
    "tree": new_tree_sha,
    "parents": [branch_sha],
})
new_commit_sha = r.json()["sha"]

# 更新分支指针
api("PATCH", f"/repos/{REPO}/git/refs/heads/feature/add-user-profile", json={
    "sha": new_commit_sha,
})

# 4. 创建 PR
r = api("POST", f"/repos/{REPO}/pulls", json={
    "title": "feat: add UserProfile component",
    "body": "新增用户主页组件，支持头像展示和文章列表。",
    "head": "feature/add-user-profile",
    "base": "main",
})
if r.status_code in (200, 201):
    pr = r.json()
    print(f"\n✅ PR 创建成功: {pr['html_url']}")
else:
    print(f"\n❌ PR 创建失败")
