"""GitHub Discussions (GraphQL): categories, list, read with comments, create, comment, mark an
answer."""

from __future__ import annotations

from mcp.server.mcpserver import Context

from gh_insights_mcp.client import GitHubError
from gh_insights_mcp.tools._common import Registrar, body_text, clamp, gh


def _owner_name(ctx: Context, repo: str) -> tuple[str, str]:
    owner, name = gh(ctx).repo(repo).removeprefix("/repos/").split("/")
    return owner, name


async def _categories(ctx: Context, repo: str) -> list[dict]:
    owner, name = _owner_name(ctx, repo)
    data = await gh(ctx).graphql(
        """query($o:String!,$n:String!){repository(owner:$o,name:$n){id
        discussionCategories(first:50){nodes{id name slug isAnswerable description}}}}""",
        {"o": owner, "n": name})
    repo_node = data.get("repository") or {}
    cats = (repo_node.get("discussionCategories") or {}).get("nodes") or []
    return [{**cat, "repository_id": repo_node.get("id")} for cat in cats]


def register(t: Registrar) -> None:
    @t.read
    async def list_discussion_categories(ctx: Context, repo: str) -> list[dict]:
        """Discussion categories of a repo (Q&A categories are answerable)."""
        return [{k: v for k, v in cat.items() if k != "repository_id"}
                for cat in await _categories(ctx, repo)]

    @t.read
    async def list_discussions(ctx: Context, repo: str, category: str = "",
                               answered: bool | None = None, limit: int = 20) -> list[dict]:
        """Recent discussions, newest activity first; filter by category name/slug and, for Q&A,
        answered state."""
        owner, name = _owner_name(ctx, repo)
        cat_id = None
        if category:
            cats = await _categories(ctx, repo)
            match = [x for x in cats if category.lower() in (x["name"].lower(), x["slug"])]
            if not match:
                raise GitHubError(f"No discussion category {category!r}; have: "
                                  f"{', '.join(x['name'] for x in cats)}")
            cat_id = match[0]["id"]
        data = await gh(ctx).graphql(
            """query($o:String!,$n:String!,$first:Int!,$cat:ID,$ans:Boolean){
            repository(owner:$o,name:$n){discussions(first:$first,categoryId:$cat,answered:$ans,
              orderBy:{field:UPDATED_AT,direction:DESC}){nodes{number title url createdAt
              updatedAt author{login} category{name} isAnswered comments{totalCount}
              upvoteCount}}}}""",
            {"o": owner, "n": name, "first": clamp(limit), "cat": cat_id, "ans": answered})
        nodes = ((data.get("repository") or {}).get("discussions") or {}).get("nodes") or []
        return [{"number": d["number"], "title": d["title"],
                 "category": (d.get("category") or {}).get("name"),
                 "author": (d.get("author") or {}).get("login"),
                 "answered": d.get("isAnswered"), "comments": d["comments"]["totalCount"],
                 "upvotes": d.get("upvoteCount"), "updated_at": d.get("updatedAt"),
                 "html_url": d.get("url")} for d in nodes]

    @t.read
    async def get_discussion(ctx: Context, repo: str, number: int, comments_limit: int = 30
                             ) -> dict:
        """A discussion with its body, accepted answer and comments (with replies)."""
        owner, name = _owner_name(ctx, repo)
        data = await gh(ctx).graphql(
            """query($o:String!,$n:String!,$num:Int!,$first:Int!){repository(owner:$o,name:$n){
            discussion(number:$num){id number title body url createdAt author{login}
              category{name} isAnswered answer{id author{login} body}
              comments(first:$first){totalCount nodes{id author{login} body createdAt
                isAnswer replies(first:10){nodes{author{login} body}}}}}}}""",
            {"o": owner, "n": name, "num": int(number), "first": clamp(comments_limit)})
        d = (data.get("repository") or {}).get("discussion")
        if not d:
            raise GitHubError(f"Discussion #{number} not found in {repo}.")
        return {
            "id": d["id"], "number": d["number"], "title": d["title"],
            "author": (d.get("author") or {}).get("login"),
            "category": (d.get("category") or {}).get("name"), "answered": d.get("isAnswered"),
            "body": body_text(d.get("body") or "", 8000), "html_url": d.get("url"),
            "comment_count": d["comments"]["totalCount"],
            "comments": [{"id": cm["id"], "author": (cm.get("author") or {}).get("login"),
                          "is_answer": cm.get("isAnswer"),
                          "body": body_text(cm.get("body") or "", 2000),
                          "replies": [{"author": (r.get("author") or {}).get("login"),
                                       "body": body_text(r.get("body") or "", 800)}
                                      for r in (cm.get("replies") or {}).get("nodes") or []]}
                         for cm in d["comments"]["nodes"]],
        }

    @t.write
    async def create_discussion(ctx: Context, repo: str, category: str, title: str,
                                body: str) -> dict:
        """Start a discussion in a category (name or slug)."""
        cats = await _categories(ctx, repo)
        match = [x for x in cats if category.lower() in (x["name"].lower(), x["slug"])]
        if not match:
            raise GitHubError(f"No discussion category {category!r}; have: "
                              f"{', '.join(x['name'] for x in cats)}")
        data = await gh(ctx).graphql(
            """mutation($r:ID!,$c:ID!,$t:String!,$b:String!){createDiscussion(input:{
            repositoryId:$r,categoryId:$c,title:$t,body:$b}){discussion{number url}}}""",
            {"r": match[0]["repository_id"], "c": match[0]["id"], "t": title, "b": body},
            mutation=True)
        d = data["createDiscussion"]["discussion"]
        return {"number": d["number"], "html_url": d["url"]}

    @t.write
    async def add_discussion_comment(ctx: Context, discussion_id: str, body: str,
                                     reply_to_comment_id: str = "") -> dict:
        """Comment on a discussion (id from get_discussion), or reply to one of its comments."""
        inp = "discussionId:$d,body:$b" + (",replyToId:$r" if reply_to_comment_id else "")
        sig = "$d:ID!,$b:String!" + (",$r:ID!" if reply_to_comment_id else "")
        variables = {"d": discussion_id, "b": body}
        if reply_to_comment_id:
            variables["r"] = reply_to_comment_id
        data = await gh(ctx).graphql(
            f"mutation({sig}){{addDiscussionComment(input:{{{inp}}}){{comment{{id url}}}}}}",
            variables, mutation=True)
        cm = data["addDiscussionComment"]["comment"]
        return {"id": cm["id"], "html_url": cm["url"]}

    @t.write
    async def mark_discussion_answer(ctx: Context, comment_id: str, unmark: bool = False) -> str:
        """Mark a comment as the accepted answer of a Q&A discussion (or unmark it)."""
        name = "unmarkDiscussionCommentAsAnswer" if unmark else "markDiscussionCommentAsAnswer"
        await gh(ctx).graphql(f"mutation($id:ID!){{{name}(input:{{id:$id}}){{clientMutationId}}}}",
                              {"id": comment_id}, mutation=True)
        return "Answer unmarked" if unmark else "Marked as answer"
