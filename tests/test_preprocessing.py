import numpy as np
from app.models.base import ColorOrder
from app.vision.preprocessing import make_blob
def test_blob_rgb_order_and_stats():
	img = np.zeros((2, 2, 3), np.uint8)
	img[..., 0] = 255                      # BGR ch0 = blue
	blob = make_blob(img, ColorOrder.RGB, 127.5, 127.5)
	assert blob.shape == (1, 3, 2, 2)
	assert blob[0, 2, 0, 0] == (255 - 127.5) / 127.5    # blue moved to ch2 (RGB)
	assert blob[0, 0, 0, 0] == -1.0                     # zeros normalized to -1
def test_blob_bgr_order_preserved():
	img = np.zeros((2, 2, 3), np.uint8)
	img[..., 0] = 255
	blob = make_blob(img, ColorOrder.BGR, 127.5, 127.5)
	assert blob[0, 0, 0, 0] == (255 - 127.5) / 127.5    # ch0 stays (AdaFace path)