import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it } from "vitest";
import { useAuth } from "../../state/auth";
import AppShell from "../AppShell";

const links = () => screen.getAllByRole("link").map((a) => a.textContent);

describe("AppShell navigation", () => {
  beforeEach(() => useAuth.setState({ role: null, token: null }));
  const show = (role: string) => { useAuth.setState({ role, token: "t" }); render(<MemoryRouter><AppShell /></MemoryRouter>); };

  it("keeps the Phase 5 ECG Viewer entry for every role", () => {
    for (const role of ["clinician", "admin", "viewer"]) {
      const { unmount } = render(<MemoryRouter><AppShell /></MemoryRouter>);
      unmount();
      useAuth.setState({ role, token: "t" });
      const r = render(<MemoryRouter><AppShell /></MemoryRouter>);
      expect(links()).toContain("ECG Viewer");
      r.unmount();
    }
  });
  it("shows the review queue only to clinicians and admin pages only to admins", () => {
    show("clinician");
    expect(links()).toEqual(["Upload", "Review queue", "Reports & History", "ECG Viewer", "Dashboard"]);
  });
  it("gives admins audit log and admin, but not the clinician review queue", () => {
    show("admin");
    expect(links()).toEqual(["Upload", "Reports & History", "ECG Viewer", "Dashboard", "Audit log", "Admin"]);
  });
  it("viewers get no upload, review, dashboard or admin links", () => {
    show("viewer");
    expect(links()).toEqual(["ECG Viewer"]);
  });
});
