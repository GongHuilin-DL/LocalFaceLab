import numpy as np
from training.evaluation import metrics as M
def test_tar_at_far_exact_threshold():
	neg = np.linspace(0.0, 0.9, 100)                    # ascending
	pos = np.linspace(0.95, 1.0, 100)
	out = M.tar_at_far(pos, neg, fars=(1e-2,))
	assert out[1e-2]["threshold"] == 0.9                # k=1 -> max negative
	assert out[1e-2]["tar"] == 1.0
def test_tar_below_resolution_returns_none():
	out = M.tar_at_far(np.array([0.9]), np.linspace(0.0, 0.5, 100), fars=(1e-3,))
	assert out[1e-3]["tar"] is None and "note" in out[1e-3]
def test_eer_separable():
	rng = np.random.default_rng(1)
	pos = rng.normal(0.7, 0.05, 2000)
	neg = rng.normal(0.3, 0.05, 2000)
	eer, thr = M.eer(pos, neg)
	assert eer < 0.02 and 0.4 < thr < 0.6
def test_fnir_at_fpir_resolution_guard():
	out = M.fnir_at_fpir(known_sims=np.array([0.6, 0.7]), unknown_sims=np.array([0.1]),
							known_hits=np.array([True, True]), fpirs=(0.003,))
	assert out[0.003]["fnir"] is None                   # 1 unknown probe cannot measure 0.3% FPIR