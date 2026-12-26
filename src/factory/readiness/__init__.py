"""Prove an app holds up (load, scale, faults, odd input, attacks) on a throwaway cluster.

    factory readiness run --root examples/practice-app

Each probe is a container that runs next to the app and exits 0 when the app holds. The
tools (k6, Schemathesis, ZAP or anything else) are named in factory.toml, not here.
"""

from factory.readiness.cluster import ClusterError, K3sCluster, image_size, prune_clusters
from factory.readiness.runner import images, run_readiness

__all__ = ["ClusterError", "K3sCluster", "image_size", "images", "prune_clusters", "run_readiness"]
