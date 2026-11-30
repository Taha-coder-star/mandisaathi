-- Task 14.2 (file 09 R-04, file 10 scenario 3b; DECISIONS.md D-064): the crop a ranked list was for. The cross-answer
-- question ("which list's number 2?") is asked only between two recent lists of the same kind and crop; after a crop
-- switch the farmer's current crop names the list. NULL for rows written before 14.2 (never ambiguous).
ALTER TABLE answer_shown ADD COLUMN crop_id text;
