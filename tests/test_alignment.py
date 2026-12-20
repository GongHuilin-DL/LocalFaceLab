import numpy as np
from app.vision.alignment import ARCFACE_112_TEMPLATE, align_face, similarity_transform
def test_template_values():
	assert ARCFACE_112_TEMPLATE.shape == (5, 2)
	assert abs(ARCFACE_112_TEMPLATE[0][0] - 38.2946) < 1e-4
def test_identity_mapping():
	kps = ARCFACE_112_TEMPLATE.copy()
	M = similarity_transform(kps, kps)
	assert np.allclose(M, np.array([[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]]), atol=1e-6)
def test_inverse_round_trip():
	theta = np.deg2rad(7.0)
	R = np.array([[np.cos(theta), -np.sin(theta)], [np.sin(theta), np.cos(theta)]])
	s, t = 1.15, np.array([120.0, 80.0])
	kps = (ARCFACE_112_TEMPLATE @ R.T) * s + t
	M = similarity_transform(kps, ARCFACE_112_TEMPLATE)
	mapped = np.c_[kps, np.ones(5)] @ M.T
	assert np.allclose(mapped, ARCFACE_112_TEMPLATE, atol=1e-6)
def test_align_face_output_shape():
	img = np.random.randint(0, 255, (300, 250, 3), np.uint8)
	kps = ARCFACE_112_TEMPLATE * 1.2 + np.array([40.0, 30.0])
	out = align_face(img, kps, 112)
	assert out.shape == (112, 112, 3)