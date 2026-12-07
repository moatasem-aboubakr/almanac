"""The frozen Almanac VN2 policy, for the official command line (``research/results/vn2/frozen_policy.json``
must exist; see ``research/experiments/vn2.py``). From the repo root, with ``PYTHONPATH=backend/src:.``::

    python research/data/raw/vn2/vn2_play.py research/experiments/vn2_policy.py \
        --out research/results/vn2/orders
"""

from research.experiments.vn2 import frozen_policy

policy = frozen_policy()
