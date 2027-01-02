/// Physical PDF pages, numbered from one in ascending order without duplicates.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct PageSelection {
    pub total_pages: u32,
    pub selected_pages: Vec<u32>,
}

impl PageSelection {
    pub fn parse(spec: &str, total_pages: u32) -> Result<Self, String> {
        if total_pages == 0 {
            return Err("source pdf has no pages".into());
        }
        let spec = spec.trim();
        if spec.is_empty() || spec.eq_ignore_ascii_case("all") {
            return Ok(Self {
                total_pages,
                selected_pages: (1..=total_pages).collect(),
            });
        }

        let parse_number = |raw: &str| {
            let raw = raw.trim();
            let page = raw
                .parse::<u32>()
                .ok()
                .filter(|_| raw.bytes().all(|b| b.is_ascii_digit()))
                .ok_or_else(|| format!("invalid page number '{raw}' in ocr.page_ranges"))?;
            if !(1..=total_pages).contains(&page) {
                return Err(format!(
                    "page number '{page}' is out of bounds for total_pages={total_pages}"
                ));
            }
            Ok(page)
        };
        let mut ranges = Vec::new();
        for token in spec.split(',') {
            let (start, end) = match token.split_once('-') {
                Some((from, to)) => (parse_number(from)?, parse_number(to)?),
                None => {
                    let page = parse_number(token)?;
                    (page, page)
                }
            };
            if start > end {
                return Err(format!(
                    "invalid page range '{token}' in ocr.page_ranges: start > end"
                ));
            }
            ranges.push((start, end));
        }
        // Expand each selected page only once, even for repeated large ranges.
        ranges.sort_unstable();
        let mut selected_pages = Vec::new();
        let mut last = 0;
        for (start, end) in ranges {
            if end > last {
                selected_pages.extend(start.max(last + 1)..=end);
                last = end;
            }
        }
        if selected_pages.is_empty() {
            return Err("ocr.page_ranges did not resolve to any page".into());
        }
        Ok(Self {
            total_pages,
            selected_pages,
        })
    }

    pub fn effective_page_count(&self) -> u32 {
        self.selected_pages.len() as u32
    }

    pub fn is_subset(&self) -> bool {
        self.effective_page_count() < self.total_pages
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn whole_book_includes_explicit_complete_coverage() {
        for spec in ["", "  ", " aLL ", "1-1169", "500-1169,1-500"] {
            let selection = PageSelection::parse(spec, 1169).unwrap();
            assert!(!selection.is_subset());
            assert_eq!(selection.selected_pages, (1..=1169).collect::<Vec<_>>());
        }
    }

    #[test]
    fn overlapping_and_out_of_order_ranges_are_a_sorted_union() {
        for spec in ["1,3-5,4-7,1000-1169", "1000-1169, 4 - 7, 3-5, 1, 1"] {
            let selection = PageSelection::parse(spec, 1169).unwrap();
            assert!(selection.is_subset());
            assert_eq!(selection.effective_page_count(), 176);
            assert_eq!(&selection.selected_pages[..7], &[1, 3, 4, 5, 6, 7, 1000]);
        }
    }

    #[test]
    fn rejects_empty_documents_bad_tokens_and_invalid_bounds() {
        assert!(PageSelection::parse("all", 0).is_err());
        for spec in [
            ",",
            "1,",
            ",1",
            "1,,2",
            "0",
            "0-1",
            "3-1",
            "4",
            "1-4",
            "x",
            "all,1",
            "1-",
            "-1",
            "+1",
            "1-2-3",
            "4294967296",
        ] {
            assert!(PageSelection::parse(spec, 3).is_err(), "{spec}");
        }
    }
}
