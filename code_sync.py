import os
import json
import base64
import socket
import urllib.request
import streamlit as st

FILES_TO_SYNC = [
    "app.py", "code_sync.py", "delivery_pdf.py", "delivery_tab.py",
    "gist_sync.py", "importer.py", "location_tab.py", "part_lookup.py",
    "pentana_bridge.py", "receiving_tab.py", "requirements.txt"
]

def _is_local():
    # Streamlit Cloud runs on Linux/Docker; Windows work PCs return False here
    if os.name == "nt":
        return True
    return socket.gethostname().lower() not in ("streamlit", "localhost") and not os.path.exists("/mount/src")

def _gh_request(url, token, data=None, method="GET"):
    headers = {
        "Authorization": f"Bearer {token}",
        "Accept": "application/vnd.github+json",
        "Content-Type": "application/json",
        "User-Agent": "Warehouse-Streamlit-Sync"
    }
    body = json.dumps(data).encode("utf-8") if data else None
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    with urllib.request.urlopen(req) as res:
        return json.loads(res.read().decode("utf-8"))

def push_code_to_github(token, owner, repo, branch="main", commit_msg="Sync code from work PC"):
    base_url = f"https://github.com{owner}/{repo}"
    
    # 1. Get the latest commit SHA on the branch
    ref_data = _gh_request(f"{base_url}/git/ref/heads/{branch}", token)
    latest_commit_sha = ref_data["object"]["sha"]
    
    commit_data = _gh_request(f"{base_url}/git/commits/{latest_commit_sha}", token)
    base_tree_sha = commit_data["tree"]["sha"]

    # 2. Fetch existing file SHAs so we only upload files that actually changed
    tree_resp = _gh_request(f"{base_url}/git/trees/{base_tree_sha}", token)
    remote_files = {item["path"]: item["sha"] for item in tree_resp.get("tree", [])}

    new_tree_items = []
    changed_names = []

    for fname in FILES_TO_SYNC:
        if not os.path.exists(fname):
            continue
        with open(fname, "rb") as f:
            raw_bytes = f.read()

        # Check if identical to remote via Git blob SHA formula
        import hashlib
        header = f"blob {len(raw_bytes)}\0".encode("utf-8")
        local_git_sha = hashlib.sha1(header + raw_bytes).hexdigest()

        if remote_files.get(fname) == local_git_sha:
            continue

        # Create blob for changed file
        blob_resp = _gh_request(
            f"{base_url}/git/blobs",
            token,
            data={"content": base64.b64encode(raw_bytes).decode("utf-8"), "encoding": "base64"},
            method="POST"
        )
        new_tree_items.append({
            "path": fname,
            "mode": "100644",
            "type": "blob",
            "sha": blob_resp["sha"]
        })
        changed_names.append(fname)

    if not new_tree_items:
        return []

    # 3. Create one single commit containing all changed files (prevents multiple Streamlit reboots)
    new_tree = _gh_request(
        f"{base_url}/git/trees",
        token,
        data={"base_tree": base_tree_sha, "tree": new_tree_items},
        method="POST"
    )
    new_commit = _gh_request(
        f"{base_url}/git/commits",
        token,
        data={"message": commit_msg, "tree": new_tree["sha"], "parents": [latest_commit_sha]},
        method="POST"
    )
    _gh_request(
        f"{base_url}/git/refs/heads/{branch}",
        token,
        data={"sha": new_commit["sha"]},
        method="PATCH"
    )
    return changed_names

def render_code_sync_sidebar():
    if not _is_local():
        return

    with st.sidebar:
        st.divider()
        st.subheader("Cloud Code Sync")
        token = st.secrets.get("GITHUB_TOKEN", "")
        owner = st.secrets.get("GITHUB_OWNER", "")
        repo = st.secrets.get("GITHUB_REPO", "")

        if not (token and owner and repo):
            st.caption("Add GITHUB_TOKEN, GITHUB_OWNER, and GITHUB_REPO to `.streamlit/secrets.toml` to enable one-click sync.")
            return

        msg = st.text_input("Update note", value="Sync from work PC", label_visibility="collapsed")
        if st.button("Sync Code to GitHub", use_container_width=True):
            try:
                with st.spinner("Checking & pushing changes..."):
                    updated = push_code_to_github(token, owner, repo, commit_msg=msg or "Sync from work PC")
                if updated:
                    st.success(f"Synced {len(updated)} file(s): {', '.join(updated)}")
                else:
                    st.info("Already up to date with GitHub.")
            except Exception as e:
                st.error(f"Sync failed: {e}")
