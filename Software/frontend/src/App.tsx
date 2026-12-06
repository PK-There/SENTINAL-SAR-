import React from "react";
import { BrowserRouter, Route, Routes } from "react-router-dom";
import { Layout } from "./components/Layout";
import { useConsoleSocket } from "./hooks/useConsoleSocket";
import { LiveConsolePage } from "./pages/LiveConsolePage";
import { MissionsPage } from "./pages/MissionsPage";
import { SettingsPage } from "./pages/SettingsPage";
import { TestBenchPage } from "./pages/TestBenchPage";

export const App: React.FC = () => {
  const { snapshot, wsConnected, sendDriveWs } = useConsoleSocket();

  return (
    <BrowserRouter>
      <Layout snapshot={snapshot} wsConnected={wsConnected}>
        <Routes>
          <Route
            path="/"
            element={<LiveConsolePage snapshot={snapshot} sendDriveWs={sendDriveWs} />}
          />
          <Route path="/missions" element={<MissionsPage snapshot={snapshot} />} />
          <Route path="/test-bench" element={<TestBenchPage />} />
          <Route path="/settings" element={<SettingsPage />} />
        </Routes>
      </Layout>
    </BrowserRouter>
  );
};

export default App;
