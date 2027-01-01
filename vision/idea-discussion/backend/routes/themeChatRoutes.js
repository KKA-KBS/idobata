import express from "express";
import {
  getThreadByUserAndQuestion,
  getThreadByUserAndTheme,
  getThreadExtractionsByTheme,
  getThreadMessagesByTheme,
  handleNewMessageByTheme,
} from "../controllers/chatController.js";
import { getConversationsByTheme } from "../controllers/conversationController.js";
import { admin, protect } from "../middleware/authMiddleware.js";
import { createChatLimiters } from "../middleware/rateLimit.js";

const router = express.Router({ mergeParams: true });

// AI を呼ぶので回数を制限する
router.post("/messages", ...createChatLimiters(), handleNewMessageByTheme);

router.get("/threads/:threadId/extractions", getThreadExtractionsByTheme);

router.get("/threads/:threadId/messages", getThreadMessagesByTheme);

// 課題と解決策の元になった会話。参加者の発言を含むので管理者に限る
router.get("/conversations", protect, admin, getConversationsByTheme);

// 既存のエンドポイント: theme IDとuser IDでスレッドを取得 (theme-level chats)
router.get("/thread", getThreadByUserAndTheme);

// 新しいエンドポイント: question IDとuser IDでスレッドを取得 (question-specific chats)
router.get("/thread-by-question", getThreadByUserAndQuestion);

export default router;
