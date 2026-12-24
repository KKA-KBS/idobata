import express from "express";
import {
  getQuestionDetails,
  getQuestionsByTheme,
  getVisualReport,
  triggerDebateAnalysisGeneration,
  triggerDigestGeneration,
  triggerPolicyGeneration,
  triggerReportGeneration,
  triggerVisualReportGeneration,
  updateQuestionVisibility,
} from "../controllers/questionController.js";
import { admin, protect } from "../middleware/authMiddleware.js";

const router = express.Router({ mergeParams: true });

router.get("/", getQuestionsByTheme);

router.patch(
  "/:questionId/visibility",
  protect,
  admin,
  updateQuestionVisibility
);

router.get("/:questionId/details", getQuestionDetails);

router.post(
  "/:questionId/generate-policy",
  protect,
  admin,
  triggerPolicyGeneration
);

router.post(
  "/:questionId/generate-digest",
  protect,
  admin,
  triggerDigestGeneration
);

router.post(
  "/:questionId/generate-visual-report",
  protect,
  admin,
  triggerVisualReportGeneration
);
router.post(
  "/:questionId/generate-report",
  protect,
  admin,
  triggerReportGeneration
);
router.post(
  "/:questionId/generate-debate-analysis",
  protect,
  admin,
  triggerDebateAnalysisGeneration
);

router.get("/:questionId/visual-report", getVisualReport);

export default router;
