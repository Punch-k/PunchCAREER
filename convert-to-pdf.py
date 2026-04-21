import os
import comtypes.client

# Get absolute path
word_doc = os.path.abspath('output/resume-nike-senior-specialist.docx')
pdf_path = os.path.abspath('output/resume-nike-senior-specialist.pdf')

# Create Word COM object
word = comtypes.client.CreateObject('Word.Application')
word.Visible = False

# Open document
doc = word.Documents.Open(word_doc)

# Save as PDF (17 = wdFormatPDF)
doc.SaveAs2(pdf_path, 17)

# Close
doc.Close()
word.Quit()

print(f'PDF created: {pdf_path}')
