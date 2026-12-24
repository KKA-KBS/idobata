import express from "express";
import {
  getProfileImage,
  getUserInfo,
  updateUserDisplayName,
  uploadProfileImage,
} from "../controllers/userController.js";
import {
  uploadSingle,
  verifyImageFile,
} from "../middleware/uploadMiddleware.js";

const router = express.Router();

router.get("/:userId", getUserInfo);

router.put("/:userId", updateUserDisplayName);

router.get("/:userId/profile-image", getProfileImage);

router.post(
  "/:userId/profile-image",
  uploadSingle("profileImage"),
  verifyImageFile,
  uploadProfileImage
);

export default router;
