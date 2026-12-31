-- EPUB: the notes of the whole book, numbered through, in one section at the end.
-- A reference is marked noteref, so an e-reader that can opens the note in a pop-up;
-- the note's number links back to the text. belbook turns the notes into one list of endnotes after pandoc.

local headings = {be = "Зноскі", ru = "Примечания", uk = "Примітки", pl = "Przypisy", de = "Anmerkungen",
  lt = "Pastabos", es = "Notas", it = "Note", cs = "Poznámky", he = "הערות"}
local notes = {}

local function note(element)
  local number = #notes + 1
  local id = tostring(number)
  local back = pandoc.Link(id, "#r" .. id, "", pandoc.Attr("", {}, {role = "doc-backlink"}))
  local blocks = element.content
  local first = blocks[1]
  if first and (first.t == "Para" or first.t == "Plain") then
    first.content:insert(1, pandoc.Space())
    first.content:insert(1, pandoc.Str("."))
    first.content:insert(1, back)
  else
    blocks:insert(1, pandoc.Plain({back, pandoc.Str(".")}))
  end
  notes[number] = pandoc.Div(blocks, pandoc.Attr("n" .. id, {}, {["epub:type"] = "footnote"}))
  return pandoc.Superscript({pandoc.Link(id, "#n" .. id, "", pandoc.Attr("r" .. id, {},
    {["epub:type"] = "noteref", role = "doc-noteref"}))})
end

function Pandoc(doc)
  doc = doc:walk({Note = note})
  if #notes == 0 then
    return doc
  end
  local lang = pandoc.utils.stringify(doc.meta.lang or "be")
  doc.blocks:insert(pandoc.Header(1, headings[lang] or "Notes", pandoc.Attr("notes", {},
    {["epub:type"] = "endnotes", role = "doc-endnotes"})))
  doc.blocks:extend(notes)
  return doc
end
