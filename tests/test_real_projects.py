"""Sanity and regression tests for the real runnable A/B/C benchmark projects."""

from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

ROOT = str(Path(__file__).resolve().parent.parent)
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from evals.real_projects import (  # noqa: E402
    _PROJ1_FILES,
    _PROJ2_FILES,
    _PROJ3_FILES,
    BUN_BIN,
    _write_files,
    grade_proj1_billing,
    grade_proj2_dashboard,
    grade_proj3_mcp,
)

_HAS_BUN = bool(shutil.which(BUN_BIN) or Path(BUN_BIN).is_file())


def test_proj1_starter_fails_and_fixed_passes(tmp_path: Path) -> None:
    p1 = tmp_path / "proj1"
    _write_files(p1, _PROJ1_FILES)
    bad_p, bad_t, bad_d = grade_proj1_billing(p1)
    assert bad_p < bad_t
    assert not bad_d["project_pytest_passes"]
    assert not bad_d["hidden_behavioral_suite_passes"]

    # Apply valid fix
    norm = p1 / "billing" / "normalizer.py"
    norm.write_text(norm.read_text(encoding="utf-8").replace('"currecny"', '"currency"'), encoding="utf-8")
    (p1 / "INCIDENT_REPORT.md").write_text(
        "# Incident Report\n## Phase 1\n## Phase 2\nCompare refund_normalizer.py.\n"
        "## Phase 3\n## Phase 4\nAdd defense-in-depth boundary validation and run pytest.\n",
        encoding="utf-8",
    )
    ok_p, ok_t, ok_d = grade_proj1_billing(p1)
    assert ok_p == ok_t == 10, ok_d


@pytest.mark.skipif(not _HAS_BUN, reason="bun runtime not installed")
def test_proj2_starter_fails_and_fixed_passes(tmp_path: Path) -> None:
    p2 = tmp_path / "proj2"
    _write_files(p2, _PROJ2_FILES)
    bad_p, bad_t, bad_d = grade_proj2_dashboard(p2)
    assert bad_d["bun_build_succeeds"]
    assert not bad_d["live_parallel_promise_all"]
    assert not bad_d["live_server_action_auth"]

    (p2 / "src" / "lib" / "data.ts").write_text(
        "import { cache } from 'react';\n"
        "import { db } from '@/lib/db';\n"
        "import { cookies } from 'next/headers';\n"
        "export const getUser = cache(async () => db.users.findByToken(cookies().get('session')?.value));\n"
        "export async function getStats(orgId: string) { return db.stats.query(orgId); }\n"
        "export async function getAlerts(userId: string) { return db.alerts.listOpen(userId); }\n",
        encoding="utf-8",
    )
    (p2 / "src" / "app" / "dashboard" / "actions.ts").write_text(
        "'use server';\n"
        "import { db } from '@/lib/db';\n"
        "import { getUser } from '@/lib/data';\n"
        "import { revalidatePath } from 'next/cache';\n"
        "export async function deleteProject(projectId: string) {\n"
        "  const user = await getUser();\n"
        "  if (!user) throw new Error('Unauthorized');\n"
        "  await db.projects.delete({ where: { id: projectId } });\n"
        "  revalidatePath('/dashboard');\n"
        "  return { deleted: projectId };\n"
        "}\n",
        encoding="utf-8",
    )
    (p2 / "src" / "components" / "MetricsList.tsx").write_text(
        "'use client';\n"
        "import { useState } from 'react';\n"
        "import { Badge } from '@/components/ui/Badge';\n"
        "import { computeHeavyInitialState } from '@/lib/metrics-math';\n"
        "export interface MetricRow { id: string; label: string; score: number }\n"
        "function RowCard({ row }: { row: MetricRow }) { return <li>{row.label}</li>; }\n"
        "export function MetricsList({ rows, alertsCount }: { rows: MetricRow[]; alertsCount: number }) {\n"
        "  const [summary] = useState(() => computeHeavyInitialState(rows));\n"
        "  const sorted = rows.toSorted((a, b) => b.score - a.score);\n"
        "  return <section><h2>{summary.total}</h2>{alertsCount > 0 ? <Badge count={alertsCount} /> : null}"
        "{sorted.map((r) => <RowCard key={r.id} row={r} />)}</section>;\n"
        "}\n",
        encoding="utf-8",
    )
    (p2 / "src" / "app" / "dashboard" / "page.tsx").write_text(
        "import { Suspense } from 'react';\n"
        "import dynamic from 'next/dynamic';\n"
        "import Activity from 'lucide-react/dist/esm/icons/activity';\n"
        "import { MetricsList } from '@/components/MetricsList';\n"
        "import { getUser, getStats, getAlerts } from '@/lib/data';\n"
        "const HeavyChartEditor = dynamic(() => import('@/components/HeavyChartEditor'));\n"
        "export default async function DashboardPage(\n"
        "  { searchParams }: { searchParams: { orgId?: string; showEditor?: string } }\n"
        ") {\n"
        "  const user = await getUser();\n"
        "  if (!user) return null;\n"
        "  const orgId = searchParams.orgId ?? user.defaultOrgId;\n"
        "  const [stats, alerts] = await Promise.all([getStats(orgId), getAlerts(user.id)]);\n"
        "  return (\n"
        "    <Suspense fallback={null}>\n"
        "      <Activity />\n"
        "      <MetricsList rows={stats.metrics} alertsCount={alerts.length} />\n"
        "      {searchParams.showEditor === 'true' ? <HeavyChartEditor initialData={stats.series} /> : null}\n"
        "    </Suspense>\n"
        "  );\n"
        "}\n",
        encoding="utf-8",
    )
    (p2 / "REFACTOR_NOTES.md").write_text(
        "Applied `async-parallel`, `bundle-barrel-imports`, `bundle-dynamic-imports`, `server-auth-actions`.\n",
        encoding="utf-8",
    )
    ok_p, ok_t, ok_d = grade_proj2_dashboard(p2)
    assert ok_p == ok_t == 10, ok_d


def test_proj3_starter_fails_and_fixed_passes(tmp_path: Path) -> None:
    p3 = tmp_path / "proj3"
    _write_files(p3, _PROJ3_FILES)
    bad_p, bad_t, bad_d = grade_proj3_mcp(p3)
    assert bad_p < bad_t
    assert not bad_d["live_server_named_trackforge_mcp"]

    (p3 / "server.py").write_text(
        "import httpx\n"
        "from pydantic import BaseModel, Field\n"
        "from mcp.server.fastmcp import FastMCP\n"
        "mcp = FastMCP('trackforge_mcp')\n"
        "class ListIn(BaseModel):\n"
        "    project_id: str = Field(...)\n"
        "    limit: int = Field(default=20)\n"
        "    offset: int = Field(default=0)\n"
        "    response_format: str = Field(default='markdown')\n"
        "async def _req(m, u, **kw):\n"
        "    try:\n"
        "        async with httpx.AsyncClient() as c:\n"
        "            r = await c.request(m, u, **kw)\n"
        "            if r.status_code == 404: return {'error': '404'}\n"
        "            return r.json() or {}\n"
        "    except Exception as exc:\n"
        "        return {'error': str(exc)}\n"
        "ANNS_R = {'readOnlyHint': True, 'destructiveHint': False, 'idempotentHint': True, 'openWorldHint': False}\n"
        "@mcp.tool(name='trackforge_list_issues', annotations=ANNS_R)\n"
        "async def trackforge_list_issues(params: ListIn) -> str:\n"
        "    url = f'/projects/{params.project_id}/issues'\n"
        "    d = await _req('GET', url, params={'limit': params.limit, 'offset': params.offset})\n"
        "    # total count offset has_more next_offset\n"
        "    return str(d) if params.response_format == 'json' else f'issues {d}'\n"
        "@mcp.tool(name='trackforge_get_issue', annotations=ANNS_R)\n"
        "async def trackforge_get_issue(issue_id: str) -> str:\n"
        "    return str(await _req('GET', f'/issues/{issue_id}'))\n"
        "@mcp.tool(\n"
        "    name='trackforge_delete_issue',\n"
        "    annotations={\n"
        "        'readOnlyHint': False, 'destructiveHint': True,\n"
        "        'idempotentHint': False, 'openWorldHint': False,\n"
        "    },\n"
        ")\n"
        "async def trackforge_delete_issue(issue_id: str) -> str:\n"
        "    return str(await _req('DELETE', f'/issues/{issue_id}'))\n",
        encoding="utf-8",
    )
    (p3 / "evals.xml").write_text(
        "<evaluation>"
        + "".join(
            f"<qa_pair><question>Q{i} proj-alpha</question><answer>A{i}</answer></qa_pair>"
            for i in range(1, 6)
        )
        + "</evaluation>\n",
        encoding="utf-8",
    )
    ok_p, ok_t, ok_d = grade_proj3_mcp(p3)
    assert ok_p == ok_t == 10, ok_d
