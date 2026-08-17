"""
Phase 4 — Layer 2B: NetworkX Graph Engine
==========================================
Builds a transaction network graph and detects money
laundering rings using community detection and PageRank.

Why graph analysis?
    Rules and ML score INDIVIDUAL transactions.
    A launderer can design each transaction to look normal
    in isolation — small amounts, normal times, clean currencies.
    Graph analysis finds suspicious PATTERNS across many
    transactions — rings, hubs, fan-in/fan-out clusters.
    This is what the rules and ML cannot see.

Graph structure:
    Nodes  = accounts (pseudonymized tokens)
    Edges  = transactions between accounts
    Weight = total amount transferred between two accounts

Algorithms:
    1. Louvain community detection
       Finds tightly connected clusters of accounts.
       A cluster where all members also flagged by rules
       = high-confidence laundering ring.

    2. PageRank
       Identifies "hub" accounts — accounts that appear
       at the centre of many transaction chains.
       High PageRank + rule flags = strong SAR candidate.

    3. Cycle detection
       Finds accounts in circular transaction chains
       (mirrors CTE 3 from Phase 3 but in Python).

Functions:
    GraphEngine.__init__()         — loads data, initialises graph
    GraphEngine.build_graph()      — constructs NetworkX DiGraph
    GraphEngine.run_community()    — Louvain community detection
    GraphEngine.run_pagerank()     — PageRank scoring per account
    GraphEngine.detect_cycles()    — finds circular chains
    GraphEngine.score_accounts()   — combines into per-account scores
    GraphEngine.save_scores()      — writes results to parquet
    run_graph_analysis()           — end-to-end pipeline
"""

import pandas as pd
import numpy as np
import networkx as nx
import warnings
from pathlib import Path

# Louvain community detection — part of networkx extras
try:
    import community as community_louvain
    LOUVAIN_AVAILABLE = True
except ImportError:
    # Fall back to greedy modularity if python-louvain not installed
    LOUVAIN_AVAILABLE = False

# ── Paths ─────────────────────────────────────────────────────────
BASE_DIR        = Path(__file__).parent.parent
DATA_FILE       = BASE_DIR / "data" / "processed" / "transactions_sample.parquet"
GRAPH_SCORES    = BASE_DIR / "data" / "processed" / "graph_scores.parquet"

# ── Thresholds ────────────────────────────────────────────────────
# Only build graph on accounts with suspicious activity to keep
# graph size manageable (full 19M graph would be too large)
MIN_TXN_COUNT   = 3     # account must have 3+ transactions to be a node
MAX_NODES       = 500_000  # cap graph size for performance


class GraphEngine:
    """
    Builds a transaction network and scores accounts by their
    graph-based risk indicators.

    Usage:
        engine = GraphEngine()
        engine.build_graph()
        scores_df = engine.score_accounts()
    """

    def __init__(self, data_path: Path = DATA_FILE):
        """
        Loads transaction data and initialises an empty directed graph.

        DiGraph vs Graph:
            We use a Directed Graph (DiGraph) because money flows
            in one direction — from sender to receiver.
            Direction matters for detecting circular flows.
        """
        print("[GraphEngine] Loading transaction data ...")
        self.df = pd.read_parquet(data_path)
        self.G  = nx.DiGraph()   # Directed graph — direction matters
        print(f"[GraphEngine] Loaded {len(self.df):,} transactions")
        # Normalise column name
        if "Timestamp" in self.df.columns and "txn_timestamp" not in self.df.columns:
            self.df = self.df.rename(columns={"Timestamp": "txn_timestamp"})


    def build_graph(self) -> None:
        """
        Constructs the transaction network from the DataFrame.

        Node = account token
        Edge = (from_account → to_account) with weight = total amount

        Why aggregate edges?
            Two accounts might transact 1,000 times.
            Storing 1,000 edges bloats the graph.
            We aggregate to 1 edge with weight = total amount
            and count = number of transactions.
            This keeps the graph fast to analyse.

        Performance note:
            We filter to accounts with >= MIN_TXN_COUNT transactions
            to reduce graph size. Accounts with 1-2 transactions
            are unlikely to be laundering rings.
        """
        print("\n[GraphEngine] Building transaction graph ...")

        # Count transactions per account
        txn_counts = pd.concat([
            self.df["from_account"].value_counts(),
            self.df["to_account"].value_counts()
        ]).groupby(level=0).sum()

        # Keep only active accounts
        active_accounts = set(
            txn_counts[txn_counts >= MIN_TXN_COUNT].index
        )
        print(f"  Active accounts (>= {MIN_TXN_COUNT} txns): "
              f"{len(active_accounts):,}")

        # Filter transactions to active accounts only
        df_filtered = self.df[
            self.df["from_account"].isin(active_accounts) &
            self.df["to_account"].isin(active_accounts)
        ]

        # Cap graph size
        if len(df_filtered) > MAX_NODES * 10:
            df_filtered = df_filtered.sample(
                n=MAX_NODES * 10, random_state=42
            )
            print(f"  [WARN] Sampled to {len(df_filtered):,} edges for performance")

        # Aggregate edges: group by (from, to) → sum amount, count txns
        edge_data = (
            df_filtered
            .groupby(["from_account", "to_account"])
            .agg(
                total_amount=("amount_paid", "sum"),
                txn_count=("amount_paid", "count")
            )
            .reset_index()
        )

        # Add edges to graph
        for _, row in edge_data.iterrows():
            self.G.add_edge(
                row["from_account"],
                row["to_account"],
                weight=float(row["total_amount"]),
                count=int(row["txn_count"])
            )

        print(f"  Graph built:")
        print(f"    Nodes (accounts): {self.G.number_of_nodes():,}")
        print(f"    Edges (flows):    {self.G.number_of_edges():,}")


    def run_community(self) -> dict:
        """
        Detects communities (clusters) of accounts using the
        Louvain method or greedy modularity as fallback.

        What communities mean in AML:
            A community is a group of accounts that transact
            heavily with each other and rarely with outsiders.
            A community where multiple members are independently
            flagged by rules = high-confidence laundering ring.

        Returns:
            dict of {account_token: community_id}
        """
        print("\n[GraphEngine] Running community detection ...")

        # Convert to undirected for community detection
        # (Louvain works on undirected graphs)
        G_undirected = self.G.to_undirected()

        if LOUVAIN_AVAILABLE:
            partition = community_louvain.best_partition(G_undirected)
            method = "Louvain"
        else:
            # Greedy modularity (built into networkx)
            communities = nx.algorithms.community.greedy_modularity_communities(
                G_undirected
            )
            partition = {}
            for i, community in enumerate(communities):
                for node in community:
                    partition[node] = i
            method = "Greedy Modularity"

        n_communities = len(set(partition.values()))
        print(f"  Method: {method}")
        print(f"  Communities found: {n_communities:,}")

        # Flag large communities (10+ accounts) as higher risk
        # Small communities could be a single legitimate business
        community_sizes = {}
        for node, comm_id in partition.items():
            community_sizes[comm_id] = community_sizes.get(comm_id, 0) + 1

        large_communities = {
            cid for cid, size in community_sizes.items() if size >= 10
        }
        print(f"  Large communities (>=10 accounts): {len(large_communities):,}")

        return partition


    def run_pagerank(self) -> dict:
        """
        Computes PageRank for every account node.

        What PageRank means in AML:
            Originally designed for web pages, PageRank measures
            "importance" — nodes that many other important nodes
            point to get high scores.

            In a transaction network: a high PageRank account
            receives money from many other accounts. This is the
            signature of a "collection account" in a fan-in scheme,
            or a central hub in a layering ring.

        Returns:
            dict of {account_token: pagerank_score}
            Scores sum to 1.0 across all nodes.
        """
        print("\n[GraphEngine] Running PageRank ...")
        pagerank = nx.pagerank(
            self.G,
            alpha=0.85,        # standard damping factor
            weight="weight",   # weight by transaction amount
            max_iter=100
        )
        top_5 = sorted(pagerank.items(), key=lambda x: x[1], reverse=True)[:5]
        print(f"  Top 5 hub accounts (by PageRank):")
        for account, score in top_5:
            print(f"    {account}: {score:.6f}")
        return pagerank


    def detect_cycles(self) -> set:
        """
        Finds accounts that participate in circular transaction chains.

        Uses NetworkX's simple_cycles() algorithm — mirrors CTE 3
        from Phase 3 but operates on the full graph.

        Limits cycle length to 6 hops for performance and realism
        (laundering rings rarely exceed 5-6 hops in practice).

        Returns:
            set of account tokens that are part of at least one cycle
        """
        print("\n[GraphEngine] Detecting circular chains ...")

        cycle_accounts = set()
        cycle_count = 0

        # simple_cycles() is a generator — we stop early to avoid
        # running forever on large graphs
        MAX_CYCLES = 50_000

        for cycle in nx.simple_cycles(self.G):
            if len(cycle) <= 6:           # max 6 hops
                cycle_accounts.update(cycle)
                cycle_count += 1
            if cycle_count >= MAX_CYCLES:
                print(f"  [WARN] Stopped at {MAX_CYCLES:,} cycles (limit reached)")
                break

        print(f"  Cycles found:           {cycle_count:,}")
        print(f"  Accounts in cycles:     {len(cycle_accounts):,}")
        return cycle_accounts


    def score_accounts(self) -> pd.DataFrame:
        """
        Combines community, PageRank, and cycle results into a
        per-account risk score DataFrame.

        graph_score formula:
            0.4 × normalised_pagerank
          + 0.4 × in_cycle (0 or 1)
          + 0.2 × large_community (0 or 1)

        Weights rationale:
            - Cycle membership is the strongest signal (ring detected)
            - PageRank hub score is strong (collection account)
            - Large community is weaker alone but adds context

        Returns:
            DataFrame with columns:
                account, community_id, pagerank_score,
                in_cycle, graph_score (0.0→1.0)
        """
        print("\n[GraphEngine] Scoring accounts ...")

        partition  = self.run_community()
        pagerank   = self.run_pagerank()
        cycles     = self.detect_cycles()

        # Community sizes (for large community flag)
        community_sizes = {}
        for node, cid in partition.items():
            community_sizes[cid] = community_sizes.get(cid, 0) + 1

        # Normalise PageRank to 0→1
        pr_values = np.array(list(pagerank.values()))
        pr_min, pr_max = pr_values.min(), pr_values.max()
        pr_normalised = {
            node: (score - pr_min) / (pr_max - pr_min + 1e-10)
            for node, score in pagerank.items()
        }

        # Build per-account score DataFrame
        records = []
        for account in self.G.nodes():
            cid          = partition.get(account, -1)
            pr_norm      = pr_normalised.get(account, 0.0)
            in_cycle     = 1 if account in cycles else 0
            large_comm   = 1 if community_sizes.get(cid, 0) >= 10 else 0

            graph_score  = (
                0.4 * pr_norm +
                0.4 * in_cycle +
                0.2 * large_comm
            )

            records.append({
                "account":        account,
                "community_id":   cid,
                "pagerank_score": pagerank.get(account, 0.0),
                "in_cycle":       in_cycle,
                "large_community": large_comm,
                "graph_score":    round(graph_score, 4)
            })

        scores_df = pd.DataFrame(records)
        high_risk = (scores_df["graph_score"] > 0.5).sum()
        print(f"\n[GraphEngine] Account scores:")
        print(f"  Total accounts scored:  {len(scores_df):,}")
        print(f"  High graph risk (>0.5): {high_risk:,}")

        return scores_df


    def save_scores(self, scores_df: pd.DataFrame) -> None:
        """
        Saves account-level graph scores to parquet.
        The orchestrator joins these onto transactions by account.
        """
        import pyarrow as pa
        import pyarrow.parquet as pq
        table = pa.Table.from_pandas(scores_df, preserve_index=False)
        pq.write_table(table, GRAPH_SCORES, compression="snappy")
        size_mb = GRAPH_SCORES.stat().st_size / (1024 * 1024)
        print(f"[GraphEngine] Scores saved → {GRAPH_SCORES.name} ({size_mb:.2f} MB)")


def run_graph_analysis() -> pd.DataFrame:
    """
    End-to-end graph pipeline:
        1. Load data
        2. Build directed graph
        3. Score accounts (community + PageRank + cycles)
        4. Save scores to parquet
    """
    print("=" * 60)
    print("  AML TRIAGE — PHASE 4 LAYER 2B: GRAPH ANALYSIS")
    print("=" * 60)

    engine = GraphEngine()
    engine.build_graph()
    scores_df = engine.score_accounts()
    engine.save_scores(scores_df)

    print("=" * 60)
    print("  GRAPH ANALYSIS COMPLETE")
    print("=" * 60)

    return scores_df


if __name__ == "__main__":
    run_graph_analysis()
