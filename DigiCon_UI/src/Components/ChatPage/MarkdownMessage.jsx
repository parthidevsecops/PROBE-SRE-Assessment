import React from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import "./MarkdownMessage.css";

/** Safely render assistant text as Markdown (raw HTML remains disabled). */
const MarkdownMessage = ({ children }) => {
  const source = typeof children === "string" ? children : "";

  return (
    <div className="markdownMessage">
      <ReactMarkdown remarkPlugins={[remarkGfm]}>{source}</ReactMarkdown>
    </div>
  );
};

export default MarkdownMessage;
