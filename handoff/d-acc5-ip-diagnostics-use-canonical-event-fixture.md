# IP diagnostics fixture uses only canonical events by default

Base acc5ea8e602fd64f0f133d6d18e22eb22123f71c, one public test file only. Exact diff is the original 6,868B with SHA256 d4515d1b002d281bb95b0d72ded58c6d47e7affd5edd6072dacaeff1a6151423. File preimage 614f244f9886aefc973636119c35f2c5e37a466bf0e396085c43ecc1590fae34, postimage 29cd3ba9fbe8fc4fae8408b55279bd7b3c147838f5c36ae11585539b4a1eec1f. Real test comparison 21/21 each; retains independent old CSV equivalence and one explicit stale native file no-fallback negative. Candidate consumes typed event fixture; does not change current samples/injected-state production formats.

--- a/tests/components/ion_processor/test_diagnostics.py
+++ b/tests/components/ion_processor/test_diagnostics.py
@@ -53,14 +53,19 @@
         for p,birth,end,reason in ((1,0,4,"acceptance_surface"),(2,0,1.5,"electrode"),(3,.5,4,"timeout")):
             events.extend([{**state(p,birth),"event":"source","reason":"none"},{**state(p,end),"event":"terminal","reason":reason}])
         samples=[state(1,1),state(1,2),state(2,1),state(3,1)]
-        self.write_csv(self.run/"simion/events.csv",events,[*columns,"event","reason"])
+        self.write_canonical_events(events)
         self.write_csv(self.run/"simion/samples.csv",samples,columns)
 
     def write_csv(self, path,rows,columns):
         with path.open("w",encoding="utf-8",newline="") as stream:
             writer=csv.DictWriter(stream,fieldnames=columns);writer.writeheader();writer.writerows(rows)
-        if path.name == "events.csv":
-            self.write_canonical_events(rows)
+
+    def read_canonical_events(self, config=None):
+        from msplatform.results.ip_particle_state import project_event_rows, read_particle_state
+
+        if config is None:
+            config = json.loads((self.run / "inputs/resolved_model.json").read_text(encoding="utf-8"))
+        return list(project_event_rows(read_particle_state(self.run / "results/particle_state.parquet"), config))
 
     def write_canonical_events(self, events):
         """Publish the current canonical table for these explicit synthetic events."""
@@ -84,7 +89,9 @@
 
     def test_current_discrete_events_read_only_canonical_product(self):
         before = prepare_data(self.run)
-        (self.run / "simion/events.csv").unlink()
+        stale = self.run / "simion/events.csv"
+        self.assertFalse(stale.exists())
+        stale.write_text("stale native events must not be read\n", encoding="utf-8")
         after = prepare_data(self.run)
         for name in ("sources", "terminals", "tracks", "exit_efficiencies"):
             self.assertEqual(after[name], before[name])
@@ -191,12 +198,10 @@
 
     def test_relative_census_and_explicit_conditional_vs_full_chain_efficiency(self):
         self.inject({1: .125, 2: 3.5, 3: 8.})
-        path = self.run/"simion/events.csv"
-        with path.open(newline="") as stream:
-            events = list(csv.DictReader(stream))
-        terminal = next(row for row in events if row["particle_id"] == "1" and row["event"] == "terminal")
+        events = self.read_canonical_events()
+        terminal = next(row for row in events if row["particle_id"] == 1 and row["event"] == "terminal")
         events.insert(events.index(terminal), dict(terminal, event="extraction_exit"))
-        self.write_csv(path, events, list(events[0]))
+        self.write_canonical_events(events)
         data = prepare_data(self.run)
         counts, _ = census(data, 3.)
         self.assertEqual(counts["source_weight_sum"], 11.625)
@@ -213,11 +218,9 @@
         self.assertEqual(full["relative_weight_reason"], "complete_upstream_mother_weights_not_recorded")
 
     def test_missing_terminal_and_missing_record_do_not_prove_survival(self):
-        path = self.run/"simion/events.csv"
-        with path.open(newline="") as stream:
-            events = list(csv.DictReader(stream))
-        events = [row for row in events if not (row["particle_id"] == "1" and row["event"] == "terminal")]
-        self.write_csv(path, events, list(events[0]))
+        events = self.read_canonical_events()
+        events = [row for row in events if not (row["particle_id"] == 1 and row["event"] == "terminal")]
+        self.write_canonical_events(events)
         data = prepare_data(self.run)
         row = state_at(data, 1, 3.)
         self.assertEqual((row["status"], row["reason"]), ("unknown", "missing_bracket"))
@@ -232,12 +235,10 @@
         config_path.write_text(json.dumps(config), encoding="utf-8")
         (self.run/"inputs/upstream_mother_census.json").write_text(
             json.dumps(dict(mother_particle_ids=[3, 1, 2])), encoding="utf-8")
-        path = self.run/"simion/events.csv"
-        with path.open(newline="") as stream:
-            events = list(csv.DictReader(stream))
-        terminal = next(row for row in events if row["particle_id"] == "1" and row["event"] == "terminal")
+        events = self.read_canonical_events()
+        terminal = next(row for row in events if row["particle_id"] == 1 and row["event"] == "terminal")
         events.insert(events.index(terminal), dict(terminal, event="extraction_exit"))
-        self.write_csv(path, events, list(events[0]))
+        self.write_canonical_events(events)
         full = prepare_data(self.run)["exit_efficiencies"]["full_chain"]
         self.assertEqual(full["denominator_particle_ids"], [3, 1, 2])
         self.assertEqual(full["count_fraction"], 1/3)
@@ -294,18 +295,20 @@
         """A rotated source changes positions/vectors, not membership or energy."""
         path=self.run/"inputs/resolved_model.json"
         config=json.loads(path.read_text())
+        events = self.read_canonical_events(config)
         config["coordinate_transform"]=dict(schema_version=1,role="rigid_transform",from_frame_id="test_local",to_frame_id="test_world",rotation=[[0,0,-1],[1,0,0],[0,-1,0]],translation_mm=[0,0,9.8])
         path.write_text(json.dumps(config),encoding="utf-8")
-        for name in ("events.csv","samples.csv"):
-            file=self.run/"simion"/name
-            with file.open(newline="") as stream:
-                reader=csv.DictReader(stream);fields=reader.fieldnames;rows=list(reader)
-            for row in rows:
-                position=to_project_position(config,[float(row[k]) for k in ("x_mm","y_mm","z_mm")])
-                velocity=to_project_vector(config,[float(row[k]) for k in ("vx_mm_us","vy_mm_us","vz_mm_us")])
-                row.update(zip(("x_mm","y_mm","z_mm"),position))
-                row.update(zip(("vx_mm_us","vy_mm_us","vz_mm_us"),velocity))
-            self.write_csv(file,rows,fields)
+        samples_path = self.run / "simion/samples.csv"
+        with samples_path.open(newline="") as stream:
+            reader = csv.DictReader(stream)
+            fields, samples = reader.fieldnames, list(reader)
+        for row in (*events, *samples):
+            position=to_project_position(config,[float(row[k]) for k in ("x_mm","y_mm","z_mm")])
+            velocity=to_project_vector(config,[float(row[k]) for k in ("vx_mm_us","vy_mm_us","vz_mm_us")])
+            row.update(zip(("x_mm","y_mm","z_mm"),position))
+            row.update(zip(("vx_mm_us","vy_mm_us","vz_mm_us"),velocity))
+        self.write_canonical_events(events)
+        self.write_csv(samples_path, samples, fields)
         data=prepare_data(self.run)
         point=state_at(data,1,.5)
         self.assertEqual((point["x_mm"],point["y_mm"],point["z_mm"]),(0,.5,9.8))
