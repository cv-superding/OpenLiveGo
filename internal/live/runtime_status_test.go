package live

import (
	"testing"

	"github.com/cv-superding/OpenLiveGo/internal/plugins"
)

func TestRuntimeStatusDoesNotClaimUnloadedVersion(t *testing.T) {
	s := &Server{runtimePlugins: map[string]*pluginActor{
		"loading-plugin": {descriptor: plugins.Descriptor{ID: "loading-plugin", Version: "2.0.0"}, status: "loading"},
		"failed-plugin":  {descriptor: plugins.Descriptor{ID: "failed-plugin", Version: "3.0.0"}, status: "failed"},
		"loaded-plugin":  {descriptor: plugins.Descriptor{ID: "loaded-plugin", Version: "1.0.0"}, status: "loaded"},
	}}
	for _, id := range []string{"loading-plugin", "failed-plugin"} {
		row := s.runtimePluginStatus(id)
		if row["loadedVersion"] != nil && row["loadedVersion"] != "" {
			t.Fatalf("%s reported unloaded version as loaded: %v", id, row)
		}
	}
	if row := s.runtimePluginStatus("loaded-plugin"); row["loadedVersion"] != "1.0.0" {
		t.Fatal(row)
	}
}
