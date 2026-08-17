"""
Phase 6 — Graph Route
=======================
GET /api/v1/graph/{account_token}

Returns the transaction network data for an account's cluster.
Used by the Power BI dashboard network visualisation page.
"""

from fastapi  import APIRouter, HTTPException
from api.database import get_conn, release_conn
from api.models   import GraphResponse, GraphNode, GraphEdge

router = APIRouter(prefix="/api/v1/graph", tags=["Graph"])


@router.get("/{account_token}", response_model=GraphResponse)
def get_account_graph(account_token: str):
    """
    Returns nodes and edges for the transaction cluster
    containing the given account.

    How it works:
        1. Find the account's community_id from aml.alerts
           (set by the graph engine in Phase 4)
        2. Find all other accounts in the same community
        3. Return all transactions between those accounts
           as nodes (accounts) and edges (transaction flows)

    The dashboard uses this to render the network graph
    showing laundering rings visually.
    """
    conn = get_conn()
    try:
        cur = conn.cursor()

        # Step 1 — Find community_id for this account
        cur.execute("""
            SELECT DISTINCT a.cluster_id
            FROM aml.alerts a
            JOIN aml.transactions t ON a.txn_id = t.txn_id
            WHERE t.from_account = %s OR t.to_account = %s
            LIMIT 1
        """, (account_token, account_token))

        row = cur.fetchone()
        if not row or row[0] is None or row[0] == -1:
            raise HTTPException(
                status_code=404,
                detail=f"No graph community found for account {account_token}"
            )
        community_id = row[0]

        # Step 2 — Find all accounts in this community
        cur.execute("""
            SELECT DISTINCT t.from_account, t.to_account
            FROM aml.alerts a
            JOIN aml.transactions t ON a.txn_id = t.txn_id
            WHERE a.cluster_id = %s
            LIMIT 500
        """, (community_id,))

        account_pairs = cur.fetchall()
        cluster_accounts = set()
        for pair in account_pairs:
            cluster_accounts.add(pair[0])
            cluster_accounts.add(pair[1])

        # Step 3 — Get transaction flows between cluster accounts
        cur.execute("""
            SELECT
                from_account,
                to_account,
                SUM(amount_paid)   AS total_amount,
                COUNT(*)           AS txn_count
            FROM aml.transactions
            WHERE from_account = ANY(%s)
              AND to_account   = ANY(%s)
            GROUP BY from_account, to_account
            ORDER BY total_amount DESC
            LIMIT 1000
        """, (list(cluster_accounts), list(cluster_accounts)))

        edge_rows = cur.fetchall()
        cur.close()

        # Build edges
        edges = [
            GraphEdge(
                source       = r[0],
                target       = r[1],
                total_amount = float(r[2]),
                txn_count    = int(r[3]),
            )
            for r in edge_rows
        ]

        # Build nodes (one per unique account in edges)
        node_accounts = set()
        for e in edges:
            node_accounts.add(e.source)
            node_accounts.add(e.target)

        nodes = [
            GraphNode(
                account      = acct,
                pagerank     = 0.0,    # enriched by graph engine output
                in_cycle     = False,
                community_id = community_id,
                graph_score  = 0.0,
            )
            for acct in node_accounts
        ]

        return GraphResponse(
            account      = account_token,
            community_id = community_id,
            nodes        = nodes,
            edges        = edges,
            node_count   = len(nodes),
            edge_count   = len(edges),
        )

    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))
    finally:
        release_conn(conn)
