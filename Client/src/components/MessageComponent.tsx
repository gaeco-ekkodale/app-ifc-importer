// Copyright (c) 2025 Ekkodale GmbH. All rights reserved.
//
// This file is part of the gaeco platform system.
//
// Use of this file is governed by the terms of the license
// in LICENSE.md at the root of this repository.
// Unauthorized copying, modification, distribution, or use of this file,
// via any medium, is strictly prohibited except as expressly permitted
// under that license.

import ReactMarkdown, { Components } from "react-markdown";
import { CircularProgress, Link, Typography, useTheme } from "@mui/material";

type MessageComponentProps = {
  message: string;
  status: string;
};

/*
  Component to display messages in the UI
  @param message: Message to be displayed
  @param status: Status of the message (loading, success, error)
*/
export const MessageComponent = ({
  message,
  status,
}: MessageComponentProps) => {
  const theme = useTheme();

  const getMessageColor = (status: string) => {
    if (status == "success") {
      return theme.palette.success.main;
    } else if (status == "error") {
      return theme.palette.error.main;
    } else {
      return theme.palette.text.primary;
    }
  };

  /*
    Open the report in a new window while hiding the URL
    @param url: URL string of the report
  */
  const openReport = (href: string) => {
    const newWindow = window.open("", "_blank");

    if (!newWindow) {
      console.error("Failed to open HTML report");
      return;
    }

    newWindow.document.title = "Report";
    const iframe = newWindow.document.createElement("iframe");
    iframe.style.width = "100%";
    iframe.style.height = "100%";
    iframe.style.border = "none";
    iframe.src = href;
    newWindow.document.body.appendChild(iframe);
  };

  /*
    Components for ReactMarkdown to handle links
  */
  const components: Components = {
    // Handle links within markdown
    a: ({ href, children }) => {
      const linkElement = href?.includes(".html") ? (
        <Link
          href={href}
          target="_blank"
          onClick={(e) => {
            e.preventDefault();
            openReport(href);
          }}
          style={{
            color: theme.palette.text.primary,
            textDecoration: "underline",
          }}
        >
          {children}
        </Link>
      ) : (
        <Link
          href={href}
          target="_blank"
          download
          style={{
            color: theme.palette.text.primary,
            textDecoration: "underline",
          }}
        >
          {children}
        </Link>
      );

      return (
        <>
          <br />
          <span
            style={{ marginRight: "5px", color: theme.palette.text.primary }}
          >
            →
          </span>
          {linkElement}
        </>
      );
    },
  };

  return (
    <Typography
      component="div"
      style={{ color: getMessageColor(status) }}
      className="pb-4 inline-flex"
    >
      <ReactMarkdown components={components}>{message}</ReactMarkdown>
      {status === "loading" ? <CircularProgress size={10} /> : ""}
      {status === "success" ? "✅" : ""}
      {status === "error" ? "❌" : ""}
    </Typography>
  );
};
