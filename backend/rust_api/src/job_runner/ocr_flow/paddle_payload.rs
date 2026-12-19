use serde_json::{json, Value};
use std::collections::BTreeMap;
use crate::ocr_provider::is_paddle_vl_18_model;

const VL_OPTIONAL_PAYLOAD: &str = include_str!("../../../../config/paddle_optional_payload.json");

pub(super) fn build_paddle_optional_payload(model: &str, max_input_images: u16, options: &BTreeMap<String, Value>) -> Value {
    let normalized = model.trim().to_ascii_lowercase();
    if normalized.contains("pp-structurev3") {
        return json!({
            "max_num_input_imgs": max_input_images,
            "markdownIgnoreLabels": [
                "header",
                "header_image",
                "footer",
                "footer_image",
                "number",
                "footnote",
                "aside_text"
            ],
            "useChartRecognition": false,
            "useRegionDetection": true,
            "useDocOrientationClassify": false,
            "useDocUnwarping": false,
            "useTextlineOrientation": false,
            "useSealRecognition": true,
            "useFormulaRecognition": true,
            "useTableRecognition": true,
            "layoutThreshold": 0.5,
            "layoutNms": true,
            "layoutUnclipRatio": 1,
            "textDetLimitType": "min",
            "textDetLimitSideLen": 64,
            "textDetThresh": 0.3,
            "textDetBoxThresh": 0.6,
            "textDetUnclipRatio": 1.5,
            "textRecScoreThresh": 0,
            "sealDetLimitType": "min",
            "sealDetLimitSideLen": 736,
            "sealDetThresh": 0.2,
            "sealDetBoxThresh": 0.6,
            "sealDetUnclipRatio": 0.5,
            "sealRecScoreThresh": 0,
            "useTableOrientationClassify": true,
            "useOcrResultsWithTableCells": true,
            "useE2eWiredTableRecModel": false,
            "useE2eWirelessTableRecModel": false,
            "useWiredTableCellsTransToHtml": false,
            "useWirelessTableCellsTransToHtml": false,
            "parseLanguage": "default",
            "visualize": false
        });
    }

    let mut payload: Value = serde_json::from_str(VL_OPTIONAL_PAYLOAD).expect("shared Paddle payload JSON is valid");
    payload["max_num_input_imgs"] = json!(max_input_images);
    if is_paddle_vl_18_model(model) {
        for key in ["restructurePages", "mergeTables", "relevelTitles"] {
            payload[key] = json!(false);
        }
    }
    for (option, key) in [("restructure_pages", "restructurePages"), ("merge_tables", "mergeTables"), ("relevel_titles", "relevelTitles"), ("use_seal_recognition", "useSealRecognition")] {
        if let Some(value) = options.get(option) { payload[key] = value.clone(); }
    }
    if is_paddle_vl_18_model(model) {
        payload["useLayoutDeform"] = options.get("use_layout_deform").cloned().unwrap_or(json!(false));
        for (option, key) in [("layout_deform_conf_thresh", "layoutDeformConfThresh"), ("layout_deform_min_roll", "layoutDeformMinRoll"), ("layout_deform_min_shear", "layoutDeformMinShear"), ("layout_deform_min_keystone", "layoutDeformMinKeystone"), ("layout_split_formula", "layoutSplitFormula")] {
            if let Some(value) = options.get(option) { payload[key] = value.clone(); }
        }
    }
    payload
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn paddle_optional_payload_sets_page_limit() {
        let payload = build_paddle_optional_payload("PaddleOCR-VL-1.5", 888, &BTreeMap::new());
        assert_eq!(payload["max_num_input_imgs"], 888);

        let structure_payload = build_paddle_optional_payload("PP-StructureV3", 777, &BTreeMap::new());
        assert_eq!(structure_payload["max_num_input_imgs"], 777);
    }

    #[test]
    fn paddle_v4_options_are_vl18_only() {
        let mut options = BTreeMap::new();
        options.insert("use_layout_deform".to_string(), json!(true));
        options.insert("layout_split_formula".to_string(), json!(true));
        let old = build_paddle_optional_payload("PaddleOCR-VL-1.6", 999, &options);
        assert!(old.get("useLayoutDeform").is_none());
        assert!(old.get("layoutSplitFormula").is_none());
        let vl18 = build_paddle_optional_payload("PaddleOCR-VL-1.8", 999, &BTreeMap::new());
        for key in ["restructurePages", "mergeTables", "relevelTitles"] {
            assert_eq!(vl18[key], false, "{key}");
        }
        assert_eq!(vl18["useLayoutDeform"], false);
        let legacy_defaults = build_paddle_optional_payload("PaddleOCR-VL-1.6", 999, &BTreeMap::new());
        assert_eq!(legacy_defaults["restructurePages"], true);
        assert_eq!(legacy_defaults["mergeTables"], true);
        assert!(vl18.get("layoutSplitFormula").is_none());
        let overridden = build_paddle_optional_payload("PaddleOCR-VL-1.8", 999, &options);
        assert_eq!(overridden["useLayoutDeform"], true);
        assert_eq!(overridden["layoutSplitFormula"], true);
    }

    #[test]
    fn paddle_v4_preserves_every_explicit_option_and_numeric_threshold() {
        let pairs = [
            ("use_seal_recognition", "useSealRecognition", json!(true)),
            ("restructure_pages", "restructurePages", json!(true)),
            ("merge_tables", "mergeTables", json!(false)),
            ("relevel_titles", "relevelTitles", json!(true)),
            ("use_layout_deform", "useLayoutDeform", json!(true)),
            ("layout_split_formula", "layoutSplitFormula", json!(false)),
            ("layout_deform_conf_thresh", "layoutDeformConfThresh", json!(0.65)),
            ("layout_deform_min_roll", "layoutDeformMinRoll", json!(1.5)),
            ("layout_deform_min_shear", "layoutDeformMinShear", json!(2)),
            ("layout_deform_min_keystone", "layoutDeformMinKeystone", json!(3)),
        ];
        let options = pairs.iter().map(|(option, _, value)| (option.to_string(), value.clone())).collect();
        let payload = build_paddle_optional_payload("PaddleOCR-VL-1.8", 999, &options);
        for (_, key, value) in pairs {
            assert_eq!(payload[key], value, "{key}");
        }
    }
}
