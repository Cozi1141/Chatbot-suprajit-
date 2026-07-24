# Image Modification Flow - SUPRABOT

## When User Mentions Changes to Retrieved Image

### **Step 1: User Uploads PDF**
- PDFs extracted to 13 pages
- Each page saved as PNG in `~/Suprabot_Storage/Visual_Assets/`
- Page images added to FAISS index with metadata (page number, filename, visual description)

### **Step 2: User Searches for Diagram**
```
User: "Show me the architecture diagram"
         ↓
ChatEngine.is_diagram_search() = TRUE
         ↓
find_diagrams(question) searches FAISS:
  - Retrieves top 20 similar pages
  - Scores them by:
    • Keyword matches
    • "has_diagram" metadata flag
    • Visual description keywords
  - Returns top 3 results with img_path
         ↓
Returns: {
  "img_path": "~/Suprabot_Storage/Visual_Assets/DLP_page_3.png",
  "source_file": "DLP on Cluster_Technical data.pdf",
  "page_num": 3,
  "description": "Shows architecture with blocks...",
  "score": 8.5
}
         ↓
Assistant shows image + "You can modify this diagram"
Stores last_diagram = { img_path, source_file, context }
```

### **Step 3: User Requests Modification** ⭐ **KEY FLOW**
```
User: "Add a GPS module to the diagram"
         ↓
ChatEngine.is_modify_request() = TRUE (keywords: "add", "modify", "update")
         ↓
Check: Do we have last_diagram stored?
  ✓ YES → Use stored image path
  ✗ NO → Find diagram first, then modify
         ↓
Call generate_modified_diagram(question, img_path, context):
```

### **Step 4: Diagram Analysis Phase**
```
Pass 1: VISION ANALYSIS
  Input: source_img_path (retrieved PDF page PNG)
  ↓
  downscale_image(img_path, max_dim=1024)
  ↓
  call_vision_sync(image_bytes, "Analyze this diagram..."):
    - Claude vision reads the PNG
    - Extracts TITLE, COMPONENTS, CONNECTIONS, LAYOUT
    - Returns structured text analysis
  ↓
  visual_inventory = "TITLE: Architecture\nCOMPONENTS: CPU, RAM, GPS\n..."
```

### **Step 5: Planning Phase**
```
Pass 2: MODIFICATION PLANNING
  Input: visual_inventory + document_context + user_question
  ↓
  Prompt Claude with:
    - Current diagram structure
    - Document context
    - User's request ("Add GPS module")
  ↓
  Claude responds with PLAN:
    TITLE: Architecture with GPS
    LAYOUT_DIRECTION: LR
    CLUSTERS: [Core Systems] [External Sensors]
    COMPONENTS: 
      cpu | CPU | EXISTING
      gps | GPS Module | NEW
      uart | UART Link | NEW
    CONNECTIONS:
      cpu -> gps | Serial Interface
    CHANGES_SUMMARY:
      - Added GPS module
      - Added UART connection
```

### **Step 6: Code Generation Phase**
```
Pass 3: GRAPHVIZ DOT CODE
  Input: PLAN (structured text)
  ↓
  Prompt Claude: "Convert this plan to Graphviz DOT"
  ↓
  Claude generates:
    [DOT_START]
    digraph G {
      rankdir=LR
      
      subgraph cluster_core {
        label = "Core Systems"
        cpu [label="CPU", style=filled, fillcolor="#BBDEFB"]
      }
      
      gps [label="GPS Module", style=filled, fillcolor="#C8E6C9"]
      uart [label="UART", style=filled, fillcolor="#C8E6C9"]
      
      cpu -> uart [label="Serial"]
      uart -> gps [label="Data"]
    }
    [DOT_END]
  ↓
  _extract_dot(response) extracts the DOT code
```

### **Step 7: Rendering Phase**
```
Pass 4: CONVERT TO PNG
  Input: DOT code
  ↓
  HAS_GRAPHVIZ = True (graphviz library installed)
  ↓
  _render_dot(dot_code):
    - Creates gv.Source(dot_code)
    - Renders to PNG
    - Saves: ~/Suprabot_Storage/Generated_Diagrams/diagram_<timestamp>.png
    - Returns png_path
```

### **Step 8: Response to User**
```
Return to Frontend:
{
  "text": "**Modified Architecture:**\n\nChanges:\n- Added GPS module\n- Added UART connection\n\nBased on: DLP on Cluster_Technical data.pdf",
  "sources": ["DLP on Cluster_Technical data.pdf"],
  "image": "~/Suprabot_Storage/Generated_Diagrams/diagram_1234567890.png"
}
         ↓
Frontend displays:
  ✓ Generated diagram image
  ✓ Change summary text
  ✓ Source file reference
  ✓ User can ask more modifications: "Now add power management"
         ↓
Update last_diagram = {
  img_path: "~/Suprabot_Storage/Generated_Diagrams/diagram_1234567890.png",
  source_file: "Generated",
  context: (document context)
}
```

### **Step 9: Follow-up Modifications**
```
User: "Now add power management"
         ↓
is_modify_request() = TRUE
last_diagram exists = TRUE
         ↓
Use last_diagram (the GENERATED one from Step 8)
         ↓
Call vision on GENERATED PNG (not original PDF)
         ↓
Claude sees: GPS module + other components
         ↓
Adds power management system
         ↓
Generates new diagram with all previous + new changes
         ↓
The modifications STACK! ✅
```

---

## Data Flow Summary

```
PDF Page (PNG)
    ↓
Vision Analysis (Claude reads image)
    ↓
Plan Generation (Claude structures changes)
    ↓
Graphviz DOT Code (Claude writes code)
    ↓
PNG Rendering (Graphviz converts to image)
    ↓
Generated Diagram
    ↓
Stored as "last_diagram" for next modification
    ↓
Next modification reads the GENERATED diagram (stacking changes)
```

---

## File Locations

| Type | Location | Example |
|------|----------|---------|
| Original PDF Pages | `~/Suprabot_Storage/Visual_Assets/` | `DLP_page_3.png` |
| Generated Diagrams | `~/Suprabot_Storage/Generated_Diagrams/` | `diagram_1234567890.png` |
| FAISS Index | `~/Suprabot_Storage/faiss_index/` | `index.faiss`, `index.pkl` |
| Vision Cache | `~/Suprabot_Storage/vision_cache.json` | Caches Claude vision analysis |

---

## Key Features

### ✅ **Multi-Step Modification**
```
User: "Show diagram"
     → Find & display
User: "Add GPS"
     → Modify diagram 1
User: "Add power management"
     → Modify diagram 2 (which already has GPS)
User: "Remove CPU, add ARM processor"
     → Modify diagram 3 (which has GPS + power management)
```
Changes stack progressively!

### ✅ **Visual Feedback**
- **EXISTING nodes**: Blue (#BBDEFB)
- **NEW nodes**: Green (#C8E6C9)
- **MODIFIED nodes**: Yellow (#FFECB3)
- **REMOVED nodes**: Red (#FFCDD2, dashed)

### ✅ **Context-Aware**
- Uses document context to understand constraints
- Validates modifications against technical specs
- Explains changes based on document content

### ✅ **Fallbacks**
- If Graphviz not installed → returns DOT code as text
- If vision fails → asks user for description
- If diagram not found → searches documents for context

---

## Temperature Settings

```
Vision Analysis     → temp=0.0 (deterministic, read image as-is)
Planning            → temp=0.2 (mostly deterministic, structured)
Dot Generation      → temp=0.1 (very structured code output)
General Q&A         → temp=0.7 (balanced creativity)
```

Lower temps = more consistent, structured outputs for code/diagrams
Higher temps = more flexible answers for text

---

## Errors Handled

1. **Image not found** → Returns "Could not read the source diagram"
2. **Graphviz not installed** → Returns plan/DOT, no PNG
3. **Vision timeout** → Continues with document context only
4. **Invalid DOT code** → Returns the plan explanation instead
5. **No diagram found** → Falls through to text-based Q&A

---

## Next Steps for User

1. ✅ Upload PDF with diagrams
2. ✅ Ask "Show me the [diagram name]"
3. ✅ Get image + explanation
4. ✅ Ask "Add [component]" or "Modify [part]"
5. ✅ Get generated diagram with changes
6. ✅ Ask more modifications (changes stack!)
7. ✅ Ask "What changed?" → Claude explains diff
8. ✅ Download/save the final diagram

