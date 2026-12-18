# Offline face detector

`face_detection_yunet_2023mar.onnx` is YuNet from OpenCV Zoo, MIT licensed.
The adjacent `LICENSE.yunet` preserves the upstream license and attribution.

Source: https://github.com/opencv/opencv_zoo/tree/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/face_detection_yunet

SHA-256: `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4`

This small model is bundled so OpenCV 5 tracking works without paid APIs,
operator accounts or runtime downloads. It detects faces, not speaker identity.
Mouth-motion tracking remains heuristic; overlapping speech is not diarized.
The renderer checks the model digest before loading it. Include this model and
license when exporting the complete release checkout.
