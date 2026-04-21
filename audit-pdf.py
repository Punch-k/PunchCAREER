"""
PDF Audit Script for Career-Ops Resume
Checks ATS compliance and formatting rules after PDF generation.
"""
import sys
import re

def audit_pdf(pdf_path):
    """Audit a generated resume PDF for formatting and ATS compliance."""

    try:
        # Try to read PDF as text (basic check for selectable text)
        import fitz  # PyMuPDF
        doc = fitz.open(pdf_path)

        issues = []
        warnings = []

        # Check page count
        if len(doc) > 1:
            issues.append(f"FAIL: Multiple pages ({len(doc)}) — must be one page only")
        else:
            print(f"[OK] Page count: 1")

        # Extract text from first page
        page = doc[0]
        text = page.get_text()
        lines = text.split('\n')

        # Check for selectable text (ATS requirement)
        if not text.strip():
            issues.append("FAIL: No selectable text — PDF may contain images only")
        else:
            print(f"[OK] Selectable text: Yes ({len(text)} chars)")

        # Check contact line (should be single line with bullets)
        contact_patterns = [r'Lansing', r'East Lansing', r'\d{3}-\d{3}-\d{4}', r'@', r'linkedin']
        contact_found = False
        for line in lines[:5]:
            if all(re.search(p, line, re.IGNORECASE) for p in contact_patterns[:3]):
                contact_found = True
                if '•' in line or '▪' in line or '-' in line:
                    print(f"[OK] Contact line: Single line with separators")
                else:
                    warnings.append("Contact line may not use proper bullet separators")
                break

        if not contact_found:
            warnings.append("Contact line not found in expected format")

        # Check section headers (should be ALL CAPS)
        expected_headers = ['EXECUTIVE SUMMARY', 'SKILLS', 'EXPERIENCE', 'EDUCATION', 'ADDITIONAL']
        found_headers = []
        for line in lines:
            line_clean = line.strip().upper()
            for header in expected_headers:
                if header in line_clean and header not in found_headers:
                    found_headers.append(header)

        print(f"[OK] Section headers found: {', '.join(found_headers)}")

        missing_headers = [h for h in expected_headers if h not in found_headers]
        if missing_headers:
            warnings.append(f"Missing standard headers: {', '.join(missing_headers)}")

        # Check for broken characters (encoding issues)
        broken_chars = ['�', '□', 'Ã', 'Â', 'Å']
        for char in broken_chars:
            if char in text:
                issues.append(f"FAIL: Broken character '{char}' found — encoding issue")

        if not any(c in text for c in broken_chars):
            print(f"[OK] Character encoding: Clean")

        # Check for tables/text boxes (basic heuristic)
        # If there are many spaces or tabs in patterns, might indicate table structure
        tab_count = text.count('\t')
        if tab_count > 20:
            warnings.append(f"High tab count ({tab_count}) — may indicate table structure (not ATS-friendly)")
        else:
            print(f"[OK] Tab count: {tab_count} (acceptable)")

        # Check work authorization line
        if 'visa' in text.lower() or 'sponsorship' in text.lower() or 'work authorization' in text.lower():
            print(f"[OK] Work authorization: Present")
        else:
            warnings.append("Work authorization line not found")

        # Check page fill percentage (minimum 70%)
        text_blocks = page.get_text("blocks")
        if text_blocks:
            min_y = min(b[1] for b in text_blocks)
            max_y = max(b[3] for b in text_blocks)
            fill_pct = ((max_y - min_y) / page.rect.height) * 100
            if fill_pct < 70:
                issues.append(f"FAIL: Page fill {fill_pct:.1f}% — minimum 70% required (content looks sparse)")
            else:
                print(f"[OK] Page fill: {fill_pct:.1f}%")
        else:
            warnings.append("Could not calculate page fill — no text blocks found")

        # Check for keyword density (top ATS keywords should appear)
        # Basic check: verify contact line is truly single-line (not split across paragraphs)
        contact_line_count = sum(
            1 for line in lines[:5]
            if re.search(r'\d{3}-\d{3}-\d{4}', line)
        )
        if contact_line_count > 1:
            issues.append("FAIL: Phone number found on multiple lines — contact line is split (ATS will misparse)")

        # Font analysis
        font_info = set()
        for block in page.get_text("dict")["blocks"]:
            if "lines" in block:
                for line in block["lines"]:
                    for span in line["spans"]:
                        font_info.add((span["font"], span["flags"]))

        print(f"[OK] Fonts used: {len(font_info)} variations")

        doc.close()

        # Summary
        print("\n" + "="*50)
        if issues:
            print("AUDIT RESULT: FAILED")
            print("\nIssues to fix:")
            for issue in issues:
                print(f"  {issue}")
        else:
            print("AUDIT RESULT: PASSED")

        if warnings:
            print("\nWarnings (review recommended):")
            for warning in warnings:
                print(f"  {warning}")

        return len(issues) == 0

    except ImportError:
        print("PyMuPDF (fitz) not installed. Install with: pip install PyMuPDF")
        print("Running basic file existence check only...")

        import os
        if os.path.exists(pdf_path):
            size = os.path.getsize(pdf_path)
            print(f"[OK] File exists: {pdf_path} ({size} bytes)")
            return True
        else:
            print(f"FAIL: File not found: {pdf_path}")
            return False
    except Exception as e:
        print(f"Error auditing PDF: {e}")
        return False

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Usage: python audit-pdf.py <path-to-pdf>")
        sys.exit(1)

    pdf_path = sys.argv[1]
    success = audit_pdf(pdf_path)
    sys.exit(0 if success else 1)
