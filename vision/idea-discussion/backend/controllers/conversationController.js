import mongoose from "mongoose";
import ChatThread from "../models/ChatThread.js";

// 課題と解決策の元になった会話を、管理者に返す。
// 意見をまとめて管理する側が、課題や解決策から元の発言をたどるために使う。
// 参加者が誰かは分からないようにする。userId とスレッドの ID は返さない。
export const getConversationsByTheme = async (req, res) => {
  const { themeId } = req.params;

  if (!mongoose.Types.ObjectId.isValid(themeId)) {
    return res.status(400).json({ error: "Invalid theme ID format" });
  }

  try {
    const threads = await ChatThread.find({
      themeId,
      $or: [
        { "extractedProblemIds.0": { $exists: true } },
        { "extractedSolutionIds.0": { $exists: true } },
      ],
    })
      .select("messages extractedProblemIds extractedSolutionIds")
      .lean();

    res.status(200).json(
      threads.map((thread) => ({
        problemIds: thread.extractedProblemIds || [],
        solutionIds: thread.extractedSolutionIds || [],
        messages: (thread.messages || []).map(
          ({ role, content, timestamp }) => ({ role, content, timestamp })
        ),
      }))
    );
  } catch (error) {
    console.error(`Error getting conversations for theme ${themeId}:`, error);
    res
      .status(500)
      .json({ error: "Internal server error while getting conversations." });
  }
};
